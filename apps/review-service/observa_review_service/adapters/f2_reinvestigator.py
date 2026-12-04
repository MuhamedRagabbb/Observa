"""The real F2 behind F6's Reinvestigator port: a human change request runs F2, bounded F3
follow-ups, then F4, and the result becomes vN+1 for review.

The work is synchronous inside the outbox delivery (the reinvestigation relay holds a long lease).
Each stage is checkpointed under <run folder>/f6/<request_id>/ (f2.json, f3.json, f3.state.json,
f4.json), so a redelivery after a crash reuses what already finished and never repeats an LLM call.
F2, F3 and F4 are imported only inside the stages: the default image and tests need none of them.
"""
import json
import logging
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol

from sqlalchemy import Engine, select

from observa_hitl.errors import F6Error
from observa_hitl.feedback import handle_revision_failed, handle_revision_ready
from observa_hitl.gate import ReviewGate
from observa_hitl.outbox import PermanentFailure
from observa_hitl.tables import reinvestigations, review_cycles
from observa_investigation.contracts import FeedbackIntent, FollowUpRequest, InvestigationResult
from observa_reports.errors import ReportError
from observa_reports.inputs import ReportInputs
from observa_reports.service import ReportService

from .run_bundles import RunBundles, RunContext, origin

log = logging.getLogger(__name__)

# (reports_dir, updated main investigation, run context, other investigations) -> (F3 public, F3 state)
CorrelateStage = Callable[[Path, InvestigationResult, RunContext, list[InvestigationResult]], tuple[dict, dict]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _publish(path: Path, text: str) -> None:
    """Write atomically: a crash leaves the old file or none, never half a checkpoint."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
                            delete=False) as stream:
        stream.write(text)
    os.chmod(stream.name, 0o644)  # NamedTemporaryFile creates 0600; the root-run F3/F4 workers share these folders
    Path(stream.name).replace(path)


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_orchestrator_like(reports_dir: Path, evidence_dir: Path | None = None, *, use_llm: bool = True):
    """Mirrors services/f3-correlation/correlation_agent/docker/run.py:make_orchestrator (not imported: that module needs langchain)."""
    from observa_investigation.agents.logs import LogsSignalAgent
    from observa_investigation.agents.metrics import MetricsSignalAgent
    from observa_investigation.agents.traces import TracesSignalAgent
    from observa_investigation.orchestrator import Orchestrator
    agents = {name: cls(str(reports_dir), use_llm=use_llm) for name, cls in (
        ("logs", LogsSignalAgent), ("metrics", MetricsSignalAgent), ("traces", TracesSignalAgent))}
    if evidence_dir and os.getenv("LOKI_URL") and os.getenv("PROMETHEUS_URL"):
        from observa_investigation.agents.live_evidence import LiveEvidence
        source = LiveEvidence(evidence_dir, os.environ["LOKI_URL"], os.environ["PROMETHEUS_URL"])
        agents["logs"].live = agents["metrics"].live = source
    return Orchestrator(agents)


def correlate_once(reports_dir: Path, updated: InvestigationResult, ctx: RunContext,
                   others: list[InvestigationResult]) -> tuple[dict, dict]:
    """One F3 pass over the revised investigation, as the normal F3 worker builds it."""
    from correlation_agent import correlate
    from correlation_agent.agent.contract import to_contract_result
    from correlation_agent.agent.history import load_history
    from correlation_agent.docker.memory import WorkerMemoryLookup
    history, inputs = load_history(reports_dir, updated.incident_id, ctx.incident_doc["snapshot_id"])
    lookup = WorkerMemoryLookup(inputs[-1], [updated, *others])
    result = correlate(updated.model_dump(), memory_lookup=lookup, history=history,
                       additional_investigations=[o.model_dump() for o in others])
    result.report.memory_search = lookup.summary
    return to_contract_result(result).model_dump(mode="json"), result.model_dump(mode="json")


def f5_recommendation_lookup(database: str) -> Callable:
    """F4's approved-incident lookup over F5's SQLite file, opened read-only per call (as F4's watcher
    does). A failure surfaces as F4's own `failed` memory search, never as fake matches."""
    def lookup(incident_id, services, query):
        from observa.f5_memory.service import IncidentMemory
        from recommendation_agent import f5_memory_lookup
        return f5_memory_lookup(IncidentMemory(str(database), read_only=True))(incident_id, services, query)
    return lookup


def _other_investigations(ctx: RunContext) -> list[InvestigationResult]:
    """The `.impact` investigation next to the run's own F2 output that the prior descends from (same
    phase), kept unchanged; none is fine. A human revision's prior (f6/<request_id>/f2.json) is followed
    back through parent_run_id, so every round gives F3 the same impact investigation."""
    main = origin(ctx.folder, ctx.prior.run_id)
    if main is None:
        return []
    impact = main.with_name(main.name.removesuffix(".json") + ".impact.json")
    return [InvestigationResult.model_validate(_read(impact))] if impact.is_file() else []


class F2Refused(Exception):
    """F2's Orchestrator.follow_up refused the request before any agent ran (its ValueError: wrong
    incident, invalid target_agents, RETRY_LIMIT_REACHED). Retrying cannot change the answer."""


class RevisionRejected(Exception):
    """The finished F2/F3/F4 outputs do not form valid report inputs. Deterministic: the same
    checkpoints would fail the same way on every retry."""


class RevisionPipeline(Protocol):
    def run(self, follow_up: FollowUpRequest, ctx: RunContext, checkpoints: Path) -> ReportInputs:
        """F2 follow-up -> F3 -> F4 for one human request.

        Raises F2Refused when F2 refuses and RevisionRejected when the outputs are not valid report
        inputs; both fail the revision visibly. Anything else (including other ValueErrors, such as a
        half-written F1 file) is retried by the outbox; an error with `retryable=False` fails the
        event at once."""


class AgentsPipeline:
    """Production pipeline: F2, bounded F3 requests to F2, then F4. Every stage is checkpointed."""

    def __init__(self, reports_dir: Path, *, orchestrator_factory=make_orchestrator_like,
                 correlate_stage: CorrelateStage | None = None, use_llm: bool = True,
                 f4_memory_lookup: Callable | None = None):
        self.reports_dir = Path(reports_dir)
        self._orchestrator_factory, self._use_llm = orchestrator_factory, use_llm
        self._correlate = correlate_stage or correlate_once  # None = the real F3 (lazy import)
        self._f4_memory_lookup = f4_memory_lookup

    def run(self, follow_up: FollowUpRequest, ctx: RunContext, checkpoints: Path) -> ReportInputs:
        checkpoints = Path(checkpoints)
        evidence_dir = ctx.folder / "f2" / "follow-up-evidence"
        updated = self._f2(follow_up, ctx, checkpoints / "f2.json", evidence_dir)
        others = _other_investigations(ctx)
        from observa_investigation.config import InvestigationConfig
        asked = set()
        for cycle in range(InvestigationConfig().max_reinvestigations + 1):
            public, state = self._f3(updated, ctx, checkpoints, others, cycle=cycle)
            requests = public.get("follow_up_requests") or []
            if not requests:
                break
            request = FollowUpRequest.model_validate(requests[0])
            signature = tuple(sorted((signal, question.strip().casefold())
                                     for signal in request.target_agents
                                     for question in request.signal_objectives.get(signal, request.objectives)))
            stop = "round_limit" if cycle == InvestigationConfig().max_reinvestigations else (
                "repeated_request" if signature in asked else None)
            if stop:
                public["status"] = "inconclusive"
                public["follow_up_requests"][0]["status"] = "rejected"
                state.setdefault("report", {})["follow_up_stop_reason"] = stop
                if state.get("follow_up_request"):
                    state["follow_up_request"]["status"] = "rejected"
                break
            asked.add(signature)
            request.source_run_id = updated.run_id
            updated = self._f2(request, ctx, checkpoints / f"f2.{cycle + 1}.json", evidence_dir,
                               prior=updated, reinvestigation_count=cycle)
        recommendation = self._f4(public, state, ctx, checkpoints / "f4.json", evidence_dir)
        bundles = RunBundles(self.reports_dir, ctx.folder.parent)
        try:
            return bundles.inputs_from(ctx.incident_doc, updated, public, recommendation,
                                       impact=others[0] if others else None)
        except ValueError as exc:
            # Deliberate second refusal path: inputs_from is pure over data already read (no I/O), so
            # its pydantic ValidationError (or F1 mapping ValueError) repeats on every retry.
            raise RevisionRejected(str(exc)) from exc

    def _f2(self, follow_up: FollowUpRequest, ctx: RunContext, path: Path, evidence_dir: Path,
            *, prior: InvestigationResult | None = None, reinvestigation_count: int = 0) -> InvestigationResult:
        if not path.is_file():
            orchestrator = self._orchestrator_factory(self.reports_dir, evidence_dir, use_llm=self._use_llm)
            # Each human request starts a fresh bounded F3 follow-up loop. Copy the prior: F2 mutates it.
            request = FollowUpRequest.model_validate(follow_up.model_dump())
            try:
                updated = orchestrator.follow_up(request, ctx.incident_doc,
                                                 (prior or ctx.prior).model_copy(deep=True),
                                                 reinvestigation_count=reinvestigation_count)
            except ValueError as exc:
                if request.status == "rejected":  # F2 marks the request before each real refusal
                    raise F2Refused(str(exc)) from exc
                raise  # any other ValueError (e.g. validation after F2's checks) is retried
            _publish(path, updated.model_dump_json(indent=2))
        # Re-read: with two workers racing, the checkpoint on disk (last writer) is the single source.
        return InvestigationResult.model_validate(_read(path))

    def _f3(self, updated: InvestigationResult, ctx: RunContext, checkpoints: Path,
            others: list[InvestigationResult], *, cycle: int = 0) -> tuple[dict, dict]:
        """f3.json = {"f2_run_id", "correlation"}: reused only when built from the checkpointed F2 run."""
        suffix = f".{cycle}" if cycle else ""
        public_path, state_path = checkpoints / f"f3{suffix}.json", checkpoints / f"f3{suffix}.state.json"
        if public_path.is_file() and state_path.is_file():
            saved = _read(public_path)
            if saved.get("f2_run_id") == updated.run_id:
                return saved["correlation"], _read(state_path)
        public, state = self._correlate(self.reports_dir, updated, ctx, others)
        _publish(state_path, json.dumps(state, indent=2))
        _publish(public_path, json.dumps({"f2_run_id": updated.run_id, "correlation": public}, indent=2))
        return public, state  # f3.json is written last: its presence means F3 is complete

    def _f4(self, public: dict, state: dict, ctx: RunContext, path: Path, evidence_dir: Path) -> dict:
        if path.is_file():
            saved = _read(path)
            if saved.get("correlation_run_id") == public.get("run_id"):  # built from this F3 result
                return saved
        from recommendation_agent import F1ReportEvidenceResolver
        from recommendation_agent.agent import pipeline
        services = (state or {}).get("report", {}).get("history", {}).get("affected_services", [])
        mapping = {eid: row.get("service", "") for row in (state or {}).get("correlated_findings", [])
                   for eid in row.get("evidence_ids", [])}
        resolver = F1ReportEvidenceResolver(self.reports_dir, public["incident_id"], follow_up_dir=evidence_dir,
                                            fallback_services=services, service_by_evidence_id=mapping)
        result, _ = pipeline.recommend_with_state(public, f3_state=state, resolver=resolver,
                                                  memory_lookup=self._f4_memory_lookup, use_llm=self._use_llm)
        recommendation = result.model_dump(mode="json")
        _publish(path, json.dumps(recommendation, indent=2))
        return recommendation


class F2Reinvestigator:
    """Satisfies F6's Reinvestigator port with the real F2/F3/F4, answering synchronously.

    Idempotent on request_id: a request that is no longer `requested` is not run again, and the
    checkpoints make a redelivery after a crash reuse finished stages. F2 refusals (F2Refused), invalid
    revision inputs (RevisionRejected) and a missing run fail the revision visibly; everything else
    propagates so the outbox retries (bounded by REINVESTIGATION_MAX_ATTEMPTS).
    """

    def __init__(self, engine: Engine, bundles: RunBundles, pipeline: RevisionPipeline, *,
                 max_review_cycles: int = 3, clock: Callable[[], datetime] = _now):
        self._engine, self._bundles, self._pipeline, self._clock = engine, bundles, pipeline, clock
        self._gate = ReviewGate(clock=clock, max_review_cycles=max_review_cycles)
        self._reports = ReportService(clock=clock)

    def request(self, follow_up: FollowUpRequest, intent: FeedbackIntent) -> None:
        request_id = follow_up.request_id
        with self._engine.connect() as conn:
            status = conn.execute(select(reinvestigations.c.status).where(
                reinvestigations.c.request_id == request_id)).scalar_one_or_none()
        if status != "requested":
            return  # already answered (completed or failed): a redelivery does nothing
        with self._engine.connect() as conn:
            cycle_state = conn.execute(select(review_cycles.c.state).where(
                review_cycles.c.review_cycle_id == follow_up.review_cycle_id)).scalar_one_or_none()
        if cycle_state != "reinvestigating":  # e.g. a newer ingest superseded it: the answer would be dropped
            log.warning("F2 request %s skipped: review cycle %s is %s, not reinvestigating", request_id,
                        follow_up.review_cycle_id, cycle_state)
            return
        try:
            ctx = self._bundles.locate(intent.incident_id, follow_up.source_run_id)
        except LookupError as exc:
            self._fail(request_id, f"F2 run not found: {exc}")
            return
        try:
            inputs = self._pipeline.run(follow_up, ctx, ctx.folder / "f6" / request_id)
        except F2Refused as exc:  # RETRY_LIMIT_REACHED, invalid targets, wrong incident
            self._fail(request_id, str(exc))
            return
        except RevisionRejected as exc:  # the second, deliberate refusal path: deterministic bad inputs
            self._fail(request_id, f"F2 revision rejected: {exc}")
            return
        except Exception as exc:
            if getattr(exc, "retryable", None) is False:
                # e.g. F3's ProviderRequestError for a rejected API key: retrying cannot help. The event
                # fails at once and the cycle keeps waiting, so an operator can fix it and requeue
                # (POST /internal/v1/outbox/{event_id}/retry); the checkpoints keep the finished stages.
                raise PermanentFailure(f"{type(exc).__name__}: {exc}") from exc
            raise
        try:
            with self._engine.begin() as conn:
                handle_revision_ready(conn, intent.report_id, inputs, follow_up.review_cycle_id,
                                      gate=self._gate, reports=self._reports, clock=self._clock)
        except (F6Error, ReportError) as exc:
            if exc.envelope.retryable:  # e.g. STORAGE_FAILURE: let the outbox retry
                raise
            if exc.envelope.code == "VALIDATION_ERROR":
                identical = isinstance(exc, F6Error) and "current_version" in (exc.envelope.details or {})
                self._fail(request_id, f"F2 found nothing new: {exc.envelope.message}" if identical
                           else f"F2 revision rejected: {exc.envelope.message}")
                return
            # A conflict: the cycle moved on (superseded, approved), so there is nothing left to answer.
            log.warning("F2 answer for %s not applied: %s", request_id, exc)

    def _fail(self, request_id: str, error: str) -> None:
        try:
            with self._engine.begin() as conn:
                handle_revision_failed(conn, request_id, error, clock=self._clock)
        except F6Error as exc:
            if exc.envelope.retryable:
                raise
            log.info("F2 failure for %s not recorded: %s", request_id, exc)
