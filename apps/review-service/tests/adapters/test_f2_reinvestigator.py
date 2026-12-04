"""F2Reinvestigator: a human change request runs F2's follow-up, then F3 and F4, and becomes vN+1 for review."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from observa_hitl.auth import ReviewerDirectory
from observa_hitl.contracts import DecisionCommand
from observa_hitl.feedback import interpret_handler, reinvestigation_handler
from observa_hitl.gate import ReviewGate
from observa_hitl.interpreter import FakeInterpreter
from observa_hitl.outbox import INTERPRET_EVENT, MEMORY_EVENT, REINVESTIGATION_EVENT, Relay
from observa_reports.service import ReportService
from observa_review_service.adapters import f2_reinvestigator as adapter
from observa_review_service.adapters.f2_reinvestigator import AgentsPipeline, F2Refused, F2Reinvestigator
from observa_review_service.adapters.run_bundles import RunBundles
from observa_review_service.db import unit_of_work
from observa_review_service.settings import Settings
from observa_review_service import worker

from agent_stubs import ScriptedF3, StubAgent
from review_helpers import CLOCK, write_reviewers
from run_fixtures import OPEN_ID, dump, f2_result, f3_public, f4_result, make_run


def test_f5_recommendation_lookup_forwards_current_symptoms(monkeypatch):
    from observa.f5_memory import service as memory_service

    seen = {}

    class FakeMemory:
        def search_approved_incidents(self, **kwargs):
            seen.update(kwargs)
            return {"status": "ok", "items": [], "error": None}

    monkeypatch.setattr(memory_service, "IncidentMemory", lambda *args, **kwargs: FakeMemory())
    lookup = adapter.f5_recommendation_lookup("memory.sqlite3")
    result = lookup("INC-current", ["payments-service"], "payment_failed payment_unavailable")
    assert result["status"] == "ok"
    assert seen["query"] == "payment_failed payment_unavailable"
    assert seen["min_matched_terms"] == 2
    assert seen["exclude_incident_id"] == "INC-current"


def clock():
    return CLOCK


def rows(engine, sql):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


@pytest.fixture()
def loop(engine, tmp_path):
    """v1 published from a real run folder, changes requested on it and interpreted: the
    reinvestigation event is ready to be delivered."""
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result())
    bundles = RunBundles(reports, runs)
    with unit_of_work(engine) as conn:
        v1 = ReportService(clock=clock).publish(conn, bundles.latest(base))
    gate = ReviewGate(clock=clock)
    with unit_of_work(engine) as conn:
        gate.open(conn, v1.report_id, 1)
    alice = ReviewerDirectory.from_file(write_reviewers(tmp_path / "reviewers.json")).get("rev-alice")
    gate.submit(lambda: unit_of_work(engine), alice, DecisionCommand(
        report_id=v1.report_id, version=1, decision="request_changes", idempotency_key="f2-1",
        feedback="Re-check the traces."))
    Relay(engine, {INTERPRET_EVENT: interpret_handler(engine, FakeInterpreter(), clock=clock)}, clock=clock).run_once()
    [(payload,)] = rows(engine, f"SELECT payload FROM outbox_events WHERE event_type='{REINVESTIGATION_EVENT}'")
    return SimpleNamespace(engine=engine, bundles=bundles, reports=reports, runs=runs, base=base, v1=v1,
                           payload=json.loads(payload))


def deliver(loop, reinvestigator):
    reinvestigation_handler(loop.engine, reinvestigator, clock=clock)(loop.payload)


def f2_for(loop, pipeline):
    return F2Reinvestigator(loop.engine, loop.bundles, pipeline, max_review_cycles=3, clock=clock)


def cycles(engine):
    return rows(engine, "SELECT report_version, state FROM review_cycles ORDER BY report_version, opened_at")


def reinvestigation(engine):
    [row] = rows(engine, "SELECT status, last_error FROM reinvestigations")
    return row


class ScriptedPipeline:
    """Stands in for F2 -> F3 -> F4: answers with changed findings, the same findings, or an error."""

    def __init__(self, bundles, *, error=None, same=False):
        self.bundles, self.error, self.same = bundles, error, same
        self.calls = []

    def run(self, follow_up, ctx, checkpoints):
        self.calls.append((follow_up.request_id, ctx.prior.run_id, checkpoints))
        if self.error is not None:
            raise self.error
        if self.same:
            return self.bundles.inputs_from(ctx.incident_doc, ctx.prior, f3_public(),
                                            f4_result().model_dump(mode="json"))
        return self.bundles.inputs_from(ctx.incident_doc, f2_result(run_id="inv-2", parent_run_id=ctx.prior.run_id),
                                        f3_public("corr-2"),
                                        f4_result("corr-2", action="Cap the retry storm").model_dump(mode="json"))


def test_revision_publishes_v2_for_review(loop):
    pipeline = ScriptedPipeline(loop.bundles)
    deliver(loop, f2_for(loop, pipeline))
    [(request_id, prior_run, checkpoints)] = pipeline.calls
    assert prior_run == "inv-1" and checkpoints == loop.base / "f6" / request_id
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]
    assert reinvestigation(loop.engine) == ("completed", None)
    assert rows(loop.engine, "SELECT current_version FROM report_heads") == [(2,)]
    assert rows(loop.engine, "SELECT f2_run_id FROM reinvestigations") == [("inv-2",)]


def test_f2_value_error_marks_revision_failed(loop):
    pipeline = ScriptedPipeline(loop.bundles, error=F2Refused("RETRY_LIMIT_REACHED: re-investigation count (2)"))
    deliver(loop, f2_for(loop, pipeline))  # no exception escapes: the outbox acknowledges the event
    assert cycles(loop.engine) == [(1, "revision_failed")]
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and "RETRY_LIMIT_REACHED" in error
    assert rows(loop.engine, "SELECT current_version FROM report_heads") == [(1,)]


def test_missing_run_folder_marks_revision_failed(loop):
    for path in sorted((loop.base / "f2").glob("*.json")):
        path.unlink()
    pipeline = ScriptedPipeline(loop.bundles)
    deliver(loop, f2_for(loop, pipeline))
    assert pipeline.calls == []
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and error.startswith("F2 run not found:")
    assert cycles(loop.engine) == [(1, "revision_failed")]


def test_a_plain_value_error_from_the_pipeline_is_retried(loop):
    pipeline = ScriptedPipeline(loop.bundles, error=ValueError("Expecting value: line 1 column 1"))
    with pytest.raises(ValueError):
        deliver(loop, f2_for(loop, pipeline))
    assert cycles(loop.engine) == [(1, "reinvestigating")]
    assert reinvestigation(loop.engine) == ("requested", None)


def test_provider_outage_is_retried(loop):
    pipeline = ScriptedPipeline(loop.bundles, error=ConnectionError("groq unreachable"))
    with pytest.raises(ConnectionError):
        deliver(loop, f2_for(loop, pipeline))
    assert cycles(loop.engine) == [(1, "reinvestigating")]
    assert reinvestigation(loop.engine) == ("requested", None)


class RejectedKey(RuntimeError):
    retryable = False  # the shape of F3's ProviderRequestError for HTTP 401


def test_non_retryable_provider_error_fails_the_event_at_once(loop):
    from observa_hitl.outbox import PermanentFailure
    pipeline = ScriptedPipeline(loop.bundles, error=RejectedKey("Groq: AuthenticationError (HTTP 401)"))
    with pytest.raises(PermanentFailure, match="RejectedKey: Groq"):
        deliver(loop, f2_for(loop, pipeline))
    assert cycles(loop.engine) == [(1, "reinvestigating")]  # kept, so a requeue can still answer it
    assert reinvestigation(loop.engine) == ("requested", None)


def test_request_is_idempotent_on_request_id(loop):
    pipeline = ScriptedPipeline(loop.bundles)
    reinvestigator = f2_for(loop, pipeline)
    deliver(loop, reinvestigator)
    deliver(loop, reinvestigator)  # a redelivery after the ack was lost
    assert len(pipeline.calls) == 1
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]
    assert rows(loop.engine, "SELECT count(*) FROM report_versions") == [(2,)]


def test_identical_revision_fails_visibly(loop):
    deliver(loop, f2_for(loop, ScriptedPipeline(loop.bundles, same=True)))
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and error.startswith("F2 found nothing new")
    assert cycles(loop.engine) == [(1, "revision_failed")]
    assert rows(loop.engine, "SELECT count(*) FROM report_versions") == [(1,)]


# ---- AgentsPipeline: the real F2 Orchestrator and F4 (no LLM), F3 scripted -------------------------

@pytest.fixture()
def agents():
    pytest.importorskip("langgraph")
    return {s: StubAgent(s) for s in ("logs", "metrics", "traces")}


def real_pipeline(loop, agents, f3):
    from observa_investigation.orchestrator import Orchestrator
    return AgentsPipeline(loop.reports, orchestrator_factory=lambda *a, **k: Orchestrator(agents),
                          correlate_stage=f3, use_llm=False)


def test_real_orchestrator_and_f4_publish_v2(loop, agents):
    dump(loop.base / "f2" / "investigation.impact.json", f2_result(run_id="inv-impact"))
    f3 = ScriptedF3()
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))
    assert [len(a.tasks) for a in agents.values()] == [0, 0, 1]  # only the agent the reviewer named
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]
    [(updated, others)] = f3.calls
    assert updated.parent_run_id == "inv-1" and others == ["inv-impact"]
    assert [f.finding_id for f in updated.traces_output.findings] == ["traces-follow-up"]
    [(f2_run,)] = rows(loop.engine, "SELECT f2_run_id FROM reinvestigations")
    assert f2_run == updated.run_id
    request_id = loop.payload["request_id"]
    folder = loop.base / "f6" / request_id
    assert sorted(p.name for p in folder.iterdir()) == ["f2.json", "f3.json", "f3.state.json", "f4.json"]
    f4 = json.loads((folder / "f4.json").read_text(encoding="utf-8"))
    assert f4["correlation_run_id"] == "corr-2" and f4["incident_id"] == OPEN_ID


def test_f3_request_collects_evidence_before_revised_report(loop, agents):
    calls = []

    def f3(reports, updated, ctx, others):
        calls.append(updated.run_id)
        public = f3_public(f"corr-{len(calls)}")
        state = {"correlated_findings": [], "report": {"history": {"affected_services": ["orders-service"]}}}
        if len(calls) == 1:
            public.update(status="partial", leading_candidate_id=None, follow_up_requests=[{
                "request_id": "f3-follow-1", "incident_id": OPEN_ID, "origin": "correlation",
                "target_agents": ["metrics"], "objectives": ["Check pool pressure for orders-service"],
                "source_run_id": updated.run_id}])
        return public, state

    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))
    assert len(calls) == 2
    assert calls[1] != calls[0]
    assert len(agents["metrics"].tasks) == 1
    folder = loop.base / "f6" / loop.payload["request_id"]
    assert (folder / "f2.1.json").is_file() and (folder / "f3.1.json").is_file()
    assert rows(loop.engine, "SELECT current_version FROM report_heads") == [(2,)]


def test_repeated_f3_request_stops_without_unbounded_followups(loop, agents):
    calls = []

    def f3(reports, updated, ctx, others):
        calls.append(updated.run_id)
        public = f3_public(f"corr-{len(calls)}")
        public.update(status="partial", leading_candidate_id=None, follow_up_requests=[{
            "request_id": f"f3-follow-{len(calls)}", "incident_id": OPEN_ID, "origin": "correlation",
            "target_agents": ["metrics"], "objectives": ["Check pool pressure for orders-service"],
            "source_run_id": updated.run_id}])
        return public, {"correlated_findings": [], "report": {"history": {"affected_services": ["orders-service"]}}}

    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))
    assert len(calls) == 2
    assert len(agents["metrics"].tasks) == 1
    assert rows(loop.engine, "SELECT current_version FROM report_heads") == [(2,)]


def request_changes_again(loop, version, feedback):
    """Request changes on `version` and interpret it; returns the new reinvestigation event payload."""
    alice = ReviewerDirectory.from_file(write_reviewers(loop.base.parent / "reviewers-2.json")).get("rev-alice")
    [(report_id,)] = rows(loop.engine, "SELECT report_id FROM report_heads")
    ReviewGate(clock=clock).submit(lambda: unit_of_work(loop.engine), alice, DecisionCommand(
        report_id=report_id, version=version, decision="request_changes",
        idempotency_key=f"f2-v{version}", feedback=feedback))
    Relay(loop.engine, {INTERPRET_EVENT: interpret_handler(loop.engine, FakeInterpreter(), clock=clock)},
          clock=clock).run_once()
    payloads = [json.loads(p) for (p,) in rows(
        loop.engine, f"SELECT payload FROM outbox_events WHERE event_type='{REINVESTIGATION_EVENT}'")]
    [newest] = [p for p in payloads if p["request_id"] != loop.payload["request_id"]]
    return newest


def test_second_change_request_reinvestigates_v2_and_publishes_v3(loop, agents):
    """PR #35 review, issue 1: v2's investigation lives in f6/<request_id>/f2.json, not in f2/. A change
    request on v2 must find it, use it as the parent run and produce v3 (not a failed revision)."""
    dump(loop.base / "f2" / "investigation.impact.json", f2_result(run_id="inv-impact"))
    f3 = ScriptedF3()
    reinvestigator = f2_for(loop, real_pipeline(loop, agents, f3))
    deliver(loop, reinvestigator)
    [(v2_run,)] = rows(loop.engine, "SELECT f2_run_id FROM reinvestigations")
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]

    first_request = loop.payload["request_id"]
    loop.payload = request_changes_again(loop, 2, "Now re-check the traces on api-gateway.")
    assert loop.payload["follow_up"]["source_run_id"] == v2_run
    deliver(loop, reinvestigator)

    status = {rid: (s, err) for rid, s, err in rows(loop.engine, "SELECT request_id, status, last_error "
                                                                 "FROM reinvestigations")}
    assert status == {first_request: ("completed", None), loop.payload["request_id"]: ("completed", None)}
    assert cycles(loop.engine) == [(1, "superseded"), (2, "superseded"), (3, "pending_review")]
    assert rows(loop.engine, "SELECT current_version FROM report_heads") == [(3,)]
    [(_, first_others), (second, second_others)] = f3.calls
    assert second.parent_run_id == v2_run  # built on v2's investigation, not on v1's
    assert first_others == second_others == ["inv-impact"]  # F3 keeps the run's impact investigation
    assert (loop.base / "f6" / loop.payload["request_id"] / "f2.json").is_file()


def test_redelivery_after_crash_reuses_checkpoints(loop, agents, monkeypatch):
    f4_pipeline = pytest.importorskip("recommendation_agent.agent.pipeline")
    f3, f4_calls = ScriptedF3(), []
    real_recommend = f4_pipeline.recommend_with_state

    def counting_recommend(*args, **kwargs):
        f4_calls.append(1)
        return real_recommend(*args, **kwargs)

    monkeypatch.setattr(f4_pipeline, "recommend_with_state", counting_recommend)
    real_ready = adapter.handle_revision_ready
    crashes = []

    def crash_once(*args, **kwargs):
        if not crashes:
            crashes.append(1)
            raise RuntimeError("worker died before the revision was stored")
        return real_ready(*args, **kwargs)

    monkeypatch.setattr(adapter, "handle_revision_ready", crash_once)
    reinvestigator = f2_for(loop, real_pipeline(loop, agents, f3))
    with pytest.raises(RuntimeError):
        deliver(loop, reinvestigator)
    assert cycles(loop.engine) == [(1, "reinvestigating")]
    deliver(loop, reinvestigator)  # the outbox redelivers the same request
    assert len(agents["traces"].tasks) == 1 and len(f3.calls) == 1 and len(f4_calls) == 1
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]
    assert rows(loop.engine, "SELECT count(*) FROM report_versions") == [(2,)]


def test_checkpoints_are_written_atomically(loop, agents):
    f3 = ScriptedF3()

    def failing_f3(*args):
        raise ConnectionError("groq down")

    pipeline = real_pipeline(loop, agents, failing_f3)
    with pytest.raises(ConnectionError):
        deliver(loop, f2_for(loop, pipeline))
    folder = loop.base / "f6" / loop.payload["request_id"]
    assert sorted(p.name for p in folder.iterdir()) == ["f2.json"]  # no temp files left, F3 not saved
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))
    assert len(agents["traces"].tasks) == 1 and len(f3.calls) == 1  # F2 reused, F3 run once


def test_f2_refusal_from_the_real_orchestrator_fails_the_revision(loop, agents):
    loop.payload["follow_up"]["target_agents"] = ["kubernetes"]
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, ScriptedF3())))
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and "invalid target_agents" in error


@pytest.mark.parametrize("error", [json.JSONDecodeError("Expecting value", "", 0),
                                   ValueError("Invalid selected snapshot")], ids=["json", "value"])
def test_value_error_after_f2_is_retried_not_a_refusal(loop, agents, error):
    """A half-written F1 file or F3's load_history ValueError is not F2 refusing: the outbox retries."""
    def failing_f3(*args):
        raise error

    with pytest.raises(type(error)):
        deliver(loop, f2_for(loop, real_pipeline(loop, agents, failing_f3)))
    assert cycles(loop.engine) == [(1, "reinvestigating")]
    assert reinvestigation(loop.engine) == ("requested", None)
    f3 = ScriptedF3()
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))  # the retry succeeds, F2 reused
    assert len(agents["traces"].tasks) == 1 and len(f3.calls) == 1
    assert cycles(loop.engine) == [(1, "superseded"), (2, "pending_review")]


def test_invalid_revision_inputs_are_rejected_visibly(loop, agents):
    """inputs_from is pure over data already read: its validation error is deterministic, so it fails
    the revision (the second refusal path) instead of burning retries."""
    doc_path = loop.reports / OPEN_ID / "incident.json"
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    doc["summary"] = None  # IncidentIn.title must be a string
    doc_path.write_text(json.dumps(doc), encoding="utf-8")
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, ScriptedF3())))
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and error.startswith("F2 revision rejected:")
    assert cycles(loop.engine) == [(1, "revision_failed")]


def test_f3_checkpoint_from_another_f2_run_is_not_reused(loop, agents):
    f3 = ScriptedF3()
    deliver(loop, f2_for(loop, real_pipeline(loop, agents, f3)))
    folder = loop.base / "f6" / loop.payload["request_id"]
    saved = json.loads((folder / "f3.json").read_text(encoding="utf-8"))
    assert saved["f2_run_id"] == json.loads((folder / "f2.json").read_text(encoding="utf-8"))["run_id"]
    f2 = json.loads((folder / "f2.json").read_text(encoding="utf-8"))
    f2["run_id"] = "RUN-other-worker"  # a concurrent worker overwrote F2's checkpoint
    (folder / "f2.json").write_text(json.dumps(f2), encoding="utf-8")
    pipeline = real_pipeline(loop, agents, f3)
    ctx = loop.bundles.locate(OPEN_ID, "inv-1")
    from observa_investigation.contracts import FollowUpRequest
    inputs = pipeline.run(FollowUpRequest.model_validate(loop.payload["follow_up"]), ctx, folder)
    assert len(f3.calls) == 2 and inputs.investigation.run_id == "RUN-other-worker"
    assert json.loads((folder / "f3.json").read_text(encoding="utf-8"))["f2_run_id"] == "RUN-other-worker"


# ---- settings and worker -------------------------------------------------------------------------

def isolate_settings(monkeypatch, tmp_path):
    """Never read a developer's local .env or exported settings."""
    monkeypatch.chdir(tmp_path)
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)


def test_settings_defaults_keep_the_fixture_reinvestigator(tmp_path, monkeypatch):
    isolate_settings(monkeypatch, tmp_path)
    s = Settings()
    assert (s.REINVESTIGATOR, s.F1_REPORTS_DIR, s.F3_RUNS_DIR) == ("fixture", "/reports", "/runs")
    assert (s.REINVESTIGATION_LEASE_SECONDS, s.REINVESTIGATION_MAX_ATTEMPTS) == (1800, 3)
    with pytest.raises(ValueError):
        Settings(REINVESTIGATOR="mock")


def test_f2_setting_wires_the_f2_reinvestigator(engine, tmp_path):
    settings = Settings(REINVESTIGATOR="f2", F1_REPORTS_DIR=str(tmp_path / "reports"),
                        F3_RUNS_DIR=str(tmp_path / "runs"))
    reinvestigator = worker._build_reinvestigator(settings, engine, clock)
    assert isinstance(reinvestigator, F2Reinvestigator)
    assert isinstance(worker._build_reinvestigator(Settings(), engine, clock),
                      worker.FixtureReinvestigator)


def test_reinvestigate_worker_rejects_short_lease(db_url, monkeypatch, capsys):
    monkeypatch.setenv("REINVESTIGATION_LEASE_SECONDS", "1319")
    with pytest.raises(SystemExit):
        worker.main(["--once", "--events", "reinvestigation", "--database-url", db_url])
    err = capsys.readouterr().err
    assert "REINVESTIGATION_LEASE_SECONDS" in err and "1320" in err
    monkeypatch.setenv("REINVESTIGATION_LEASE_SECONDS", "1320")
    worker.main(["--once", "--events", "reinvestigation", "--database-url", db_url])


def test_worker_rejects_unknown_event_names(db_url, capsys):
    with pytest.raises(SystemExit):
        worker.main(["--once", "--events", "memory,interpert", "--database-url", db_url])
    err = capsys.readouterr().err
    assert "interpert" in err and "memory, interpret, reinvestigation" in err


def test_event_selection_builds_relays_with_their_own_lease(engine, tmp_path, monkeypatch):
    isolate_settings(monkeypatch, tmp_path)
    settings = Settings(OUTBOX_LEASE_SECONDS=60, OUTBOX_MAX_ATTEMPTS=8)
    legacy = worker.build_relays(settings, engine, events=None)
    assert [(r._event_types, r._lease.total_seconds(), r._max_attempts) for r in legacy] == \
        [({MEMORY_EVENT, INTERPRET_EVENT, REINVESTIGATION_EVENT}, 60, 8)]
    split = worker.build_relays(settings, engine, events=frozenset({MEMORY_EVENT, INTERPRET_EVENT}))
    assert [(r._event_types, r._lease.total_seconds(), r._max_attempts) for r in split] == \
        [({MEMORY_EVENT, INTERPRET_EVENT}, 60, 8)]
    # batch=1: every claimed row shares one claimed_until, so a second queued run would start late in
    # (or after) its lease and could be claimed twice
    slow = worker.build_relays(settings, engine, events=frozenset({REINVESTIGATION_EVENT}))
    assert [(r._event_types, r._lease.total_seconds(), r._max_attempts, r._batch) for r in slow] == \
        [({REINVESTIGATION_EVENT}, 1800, 3, 1)]
    f2_all = worker.build_relays(Settings(REINVESTIGATOR="f2"), engine, events=None)
    assert [(r._event_types, r._lease.total_seconds(), r._batch) for r in f2_all] == \
        [({MEMORY_EVENT, INTERPRET_EVENT}, 60, 20), ({REINVESTIGATION_EVENT}, 1800, 1)]


def test_reinvestigation_worker_builds_only_its_own_adapters(db_url, tmp_path, monkeypatch):
    """review-reinvestigate loads apps/review-service/.env (INTERPRETER=groq, MEMORY_SINK=f5) but its entrypoint
    unsets the Groq key and /memory is read-only: it must not build the interpreter or the F5 sink."""
    isolate_settings(monkeypatch, tmp_path)
    monkeypatch.setenv("INTERPRETER", "groq")
    monkeypatch.setenv("MEMORY_SINK", "f5")
    monkeypatch.setenv("F5_VIEWER_TOKEN", "t")
    with pytest.raises(Exception):  # the real GroqInterpreter refuses an empty key
        worker.build_interpreter(Settings())

    def refuse(*args, **kwargs):
        raise AssertionError("built an adapter this worker does not run")

    monkeypatch.setattr(worker, "_build_memory_sink", refuse)
    worker.main(["--once", "--events", "reinvestigation", "--database-url", db_url])
    # the other selection still builds what it runs
    with pytest.raises(AssertionError):
        worker.main(["--once", "--events", "memory", "--database-url", db_url])


# ---- F2Reinvestigator: superseded cycles and refusal detection -------------------------------------

def test_superseded_cycle_skips_the_pipeline(loop, caplog):
    """The handler saw the cycle reinvestigating; a newer ingest supersedes it before the adapter runs."""
    pipeline = ScriptedPipeline(loop.bundles)
    real = f2_for(loop, pipeline)

    def superseded_first(follow_up, intent):
        with loop.engine.begin() as conn:
            conn.execute(text("UPDATE review_cycles SET state='superseded'"))
        real.request(follow_up, intent)

    with caplog.at_level("WARNING", logger=adapter.log.name):
        deliver(loop, SimpleNamespace(request=superseded_first))
    assert pipeline.calls == []
    assert reinvestigation(loop.engine) == ("requested", None)
    [record] = [r for r in caplog.records if r.levelname == "WARNING"]
    assert loop.payload["follow_up"]["request_id"] in record.getMessage()
    assert loop.payload["follow_up"]["review_cycle_id"] in record.getMessage()


def test_not_applied_answer_is_logged_at_warning(loop, caplog, monkeypatch):
    pipeline = ScriptedPipeline(loop.bundles)

    def moved_on(*args, **kwargs):
        from observa_hitl.errors import F6Error
        raise F6Error("VERSION_CONFLICT", "cycle moved on", operation_id="op-1")

    monkeypatch.setattr(adapter, "handle_revision_ready", moved_on)
    with caplog.at_level("WARNING", logger=adapter.log.name):
        deliver(loop, f2_for(loop, pipeline))
    assert any(r.levelname == "WARNING" and "not applied" in r.getMessage() for r in caplog.records)


class StubOrchestrator:
    def __init__(self, error, reject=False):
        self.error, self.reject = error, reject

    def follow_up(self, request, *args, **kwargs):
        if self.reject:
            request.status = "rejected"
        raise self.error


def stub_pipeline(loop, error, reject=False):
    return AgentsPipeline(loop.reports, orchestrator_factory=lambda *a, **k: StubOrchestrator(error, reject),
                          correlate_stage=ScriptedF3(), use_llm=False)


def test_value_error_from_f2_without_a_rejected_request_is_retried(loop):
    with pytest.raises(ValueError):
        deliver(loop, f2_for(loop, stub_pipeline(loop, ValueError("1 validation error for X"))))
    assert cycles(loop.engine) == [(1, "reinvestigating")]
    assert reinvestigation(loop.engine) == ("requested", None)


def test_value_error_from_f2_with_a_rejected_request_is_a_refusal(loop):
    deliver(loop, f2_for(loop, stub_pipeline(loop, ValueError("RETRY_LIMIT_REACHED"), reject=True)))
    status, error = reinvestigation(loop.engine)
    assert status == "failed" and "RETRY_LIMIT_REACHED" in error
