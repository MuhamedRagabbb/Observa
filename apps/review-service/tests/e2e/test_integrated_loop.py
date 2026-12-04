"""In-process end to end on the real teammate code: ingest from a run folder, the real F5 memory
behind the worker, the real F2 Orchestrator (stub signal agents), a scripted F3 and the real F4
(no LLM). Only the signal agents, F3's LLM and the Groq interpreter are stand-ins.

    run folder -> ingest -> v1 -> approve -> one F5 record
    run folder -> ingest -> v1 -> request changes -> interpret -> F2/F3/F4 -> v2 -> approve v2 -> F5 record
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("langgraph")
pytest.importorskip("recommendation_agent")
pytest.importorskip("observa.f5_memory")

from observa.f5_memory.f6_handoff import IncidentMemorySink  # noqa: E402
from observa.f5_memory.service import IncidentMemory  # noqa: E402
from observa.f5_memory.validation import MemoryOperationError  # noqa: E402
from observa_hitl.auth import ReviewerDirectory  # noqa: E402
from observa_hitl.interpreter import FakeInterpreter  # noqa: E402
from observa_investigation.orchestrator import Orchestrator  # noqa: E402
from observa_review_service.adapters.f2_reinvestigator import AgentsPipeline, F2Reinvestigator  # noqa: E402
from observa_review_service.adapters.f5_memory import F5MemorySink  # noqa: E402
from observa_review_service.adapters.run_bundles import RunBundles  # noqa: E402
from observa_review_service.app import create_app  # noqa: E402
from observa_review_service.ingest import ingest_once  # noqa: E402
from observa_review_service.settings import Settings  # noqa: E402
from observa_review_service.worker import build_relay, drain  # noqa: E402

from agent_stubs import ScriptedF3, StubAgent  # noqa: E402
from review_helpers import SERVICE_TOKEN, sha, write_reviewers  # noqa: E402
from run_fixtures import OPEN_ID, dump, f1_doc, f1_snapshot, f2_result, f3_public, f4_result, make_run, resolved  # noqa: E402

ALICE = {"Authorization": "Bearer alice-token"}
F5_VIEWER = {"Authorization": "Bearer f5-viewer-token"}


class Clock:
    def __init__(self):
        self.offset = timedelta()

    def __call__(self):
        return datetime.now(timezone.utc) + self.offset


class AppReviewServiceClient:
    """F5's ReviewServiceClient over the in-process app, mapping errors like HttpReviewServiceClient."""

    def __init__(self, http, headers):
        self._http, self._headers = http, headers

    def _get(self, path):
        response = self._http.get(path, headers=self._headers)
        if response.status_code == 404:
            raise MemoryOperationError("NOT_FOUND", "Review service: not found")
        if response.status_code in (401, 403):
            raise MemoryOperationError("NOT_AUTHORIZED", "Review service refused the read; check the viewer token")
        if response.status_code >= 400:
            raise MemoryOperationError("SOURCE_UNAVAILABLE", f"Review service returned HTTP {response.status_code}",
                                       response.status_code >= 500)
        return response.json()

    def report_version(self, report_id, version):
        return self._get(f"/api/v1/reports/{report_id}/versions/{version}")

    def review(self, report_id):
        return self._get(f"/api/v1/reports/{report_id}/review")


class Stack:
    pass


@pytest.fixture()
def stack(engine, tmp_path):
    reports, runs, base = make_run(tmp_path, f2=f2_result(), f3=f3_public(), f4=f4_result())
    f1_snapshot(reports, resolved(f1_doc("open")), "final-e2e")
    dump(base / "f3" / ".state" / "correlation.json", {
        "source_run_id": "inv-1", "report": {"history": {"phase": "final", "snapshot_id": "final-e2e"}}})
    dump(base / "f3" / "output.json", f3_public())
    dump(base / "f4" / "output.json", f4_result())
    bundles = RunBundles(reports, runs)
    settings = Settings(SERVICE_TOKEN_SHA256=sha(SERVICE_TOKEN), REVIEWERS_FILE=str(tmp_path / "none.json"),
                        MEMORY_SINK_DIR=str(tmp_path / "memory"), INTERPRETER="fake")
    directory = ReviewerDirectory.from_file(write_reviewers(tmp_path / "reviewers.json"))
    agents = {s: StubAgent(s) for s in ("logs", "metrics", "traces")}
    f3, clock = ScriptedF3(), Clock()
    pipeline = AgentsPipeline(reports, orchestrator_factory=lambda *a, **k: Orchestrator(agents),
                              correlate_stage=f3, use_llm=False)
    with TestClient(create_app(settings=settings, engine=engine, reviewers=directory, session_secret="e2e")) as http:
        inner = IncidentMemorySink.connect(str(tmp_path / "f5.sqlite3"), AppReviewServiceClient(http, F5_VIEWER))
        relay = build_relay(settings, engine, memory_sink=F5MemorySink(inner), interpreter=FakeInterpreter(), clock=clock,
                            reinvestigator=F2Reinvestigator(engine, bundles, pipeline, max_review_cycles=3, clock=clock))
        s = Stack()
        s.http, s.bundles, s.relay, s.agents, s.f3 = http, bundles, relay, agents, f3
        s.memory, s.base = IncidentMemory(str(tmp_path / "f5.sqlite3")), base
        yield s


def ingest(s):
    return ingest_once(s.bundles, s.http, SERVICE_TOKEN)


def decide(s, report_id, version, decision, key, feedback=None):
    return s.http.post(f"/api/v1/reports/{report_id}/versions/{version}/decisions",
                       json={"decision": decision, "feedback": feedback}, headers={**ALICE, "Idempotency-Key": key})


def versions(s, report_id):
    return [(v["version"], v["review_status"]) for v in
            s.http.get(f"/api/v1/reports/{report_id}/versions", headers=ALICE).json()]


def only_report(s):
    [item] = s.http.get("/api/v1/reports", headers=ALICE).json()
    return item["report_id"]


def test_ingest_approve_stores_one_f5_record_found_by_check_memory(stack):
    s = stack
    assert ingest(s) == 1 and ingest(s) == 0  # the second pass sees the recorded digest
    report_id = only_report(s)
    assert versions(s, report_id) == [(1, "pending_review")]
    assert s.memory.list_approved_versions(OPEN_ID) == []  # nothing in memory before approval
    assert decide(s, report_id, 1, "approve", "approve-1").status_code == 201
    assert drain(s.relay) >= 1
    [item] = s.memory.list_approved_versions(OPEN_ID)
    assert (item["approved_version"], item["source_incident_id"]) == (1, OPEN_ID)
    drain(s.relay)  # a second pass changes nothing
    assert len(s.memory.list_approved_versions(OPEN_ID)) == 1
    review = s.http.get(f"/api/v1/reports/{report_id}/review", headers=ALICE).json()
    assert [d["memory_sync_status"] for d in review["decisions"]] == ["stored"]
    found = s.memory.check_memory({"incident_id": "INC-NEW", "title": "orders-service pool exhausted",
                                   "affected_services": ["orders-service"]})
    assert found["status"] == "ok" and [i["source_incident_id"] for i in found["items"]] == [OPEN_ID]


def test_f5_viewer_token_is_read_only(stack):
    ingest(stack)
    report_id = only_report(stack)
    denied = stack.http.post(f"/api/v1/reports/{report_id}/versions/1/decisions",
                             json={"decision": "approve"}, headers={**F5_VIEWER, "Idempotency-Key": "k"})
    assert denied.status_code == 403


def test_request_changes_runs_real_f2_f4_then_approve_v2_is_stored(stack):
    s = stack
    ingest(s)
    report_id = only_report(s)
    assert decide(s, report_id, 1, "request_changes", "rc-1", "Re-check the traces.").status_code == 201
    assert drain(s.relay) >= 2  # interpret, then the re-investigation
    assert versions(s, report_id) == [(1, "changes_requested"), (2, "pending_review")]
    assert [len(a.tasks) for a in s.agents.values()] == [0, 0, 1]  # only the agent the reviewer named
    assert len(s.f3.calls) == 1
    assert s.memory.list_approved_versions(OPEN_ID) == []  # a revision is not memory
    v2 = s.http.get(f"/api/v1/reports/{report_id}", headers=ALICE).json()["report_version"]
    assert v2["version"] == 2 and v2["previous_version"] == 1
    assert decide(s, report_id, 2, "approve", "approve-2").status_code == 201
    drain(s.relay)
    [item] = s.memory.list_approved_versions(OPEN_ID)
    assert item["approved_version"] == 2
    review = s.http.get(f"/api/v1/reports/{report_id}/review", headers=ALICE).json()
    assert [d["memory_sync_status"] for d in review["decisions"]] == ["not_requested", "stored"]
