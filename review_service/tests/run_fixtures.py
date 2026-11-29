"""Builds real teammate run folders (F1 doc, F2/F3/F4 outputs) in a temp directory."""
from observa_testkit import repo_root
import json
from pathlib import Path

from observa_investigation.contracts import InvestigationResult, SignalOutput
from recommendation_agent.agent.contracts import ContractRecommendationOption, RecommendationResult

SAMPLE = json.loads((repo_root() / "fixtures" / "f1_incident_sample.json")
                    .read_text(encoding="utf-8"))
OPEN_ID = "INC-F1-SAMPLE-OPEN"
FOLDER = f"{OPEN_ID}-20261104T090100Z-abc123"
LINK = {"evidence_id": "ev-1", "relation": "supports", "reference_valid": True,
        "relevance_status": "relevant", "support_status": "supported"}


def f1_doc(key="open"):
    return json.loads(json.dumps(SAMPLE["incidents"][key]))


def f2_result(run_id="inv-1", incident_id=OPEN_ID, **extra) -> InvestigationResult:
    out = SignalOutput(status="completed")
    return InvestigationResult(incident_id=incident_id, run_id=run_id, logs_output=out, metrics_output=out,
                               traces_output=out, status="completed", investigation_plan_id="plan-1", **extra)


def f3_public(run_id="corr-1", incident_id=OPEN_ID) -> dict:
    return {"incident_id": incident_id, "run_id": run_id,
            "root_cause_candidates": [{"candidate_id": "CAUSE-1", "description": "orders-service: pool exhausted",
                                       "evidence_links": [LINK], "uncertainty": None}],
            "leading_candidate_id": "CAUSE-1", "missing_evidence": [], "status": "completed",
            "follow_up_requests": []}


def f4_result(corr_run_id="corr-1", incident_id=OPEN_ID, action="Raise the pool size") -> RecommendationResult:
    option = ContractRecommendationOption(recommendation_id="REC-1", action=action, action_type="remediation",
                                          evidence_links=[LINK], validation="supported", rationale="Pool is saturated.")
    return RecommendationResult(incident_id=incident_id, correlation_run_id=corr_run_id,
                                recommendation_options=[option], ranked_recommendation_ids=["REC-1"],
                                top_recommendation_id="REC-1", status="completed")


def dump(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = payload.model_dump(mode="json") if hasattr(payload, "model_dump") else payload
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def f1_snapshot(reports: Path, doc: dict, snapshot_id: str, *, live: bool = True) -> dict:
    """Publish an F1 snapshot the way F1 does: <reports>/<INC>/snapshots/<id>/incident.json (kept for
    good) and, when `live`, the same document as the current <reports>/<INC>/incident.json."""
    doc = {**doc, "snapshot_id": snapshot_id}
    dump(reports / doc["id"] / "snapshots" / snapshot_id / "incident.json", doc)
    if live:
        dump(reports / doc["id"] / "incident.json", doc)
    return doc


def resolved(doc: dict, at="2026-11-04T11:00:00Z") -> dict:
    """The same incident after F1 recorded its recovery."""
    return {**doc, "status": "resolved", "resolved_at": at}


def f3_state(path: Path, snapshot_id: str, phase: str = "initial") -> Path:
    """F3's saved CorrelationResult: report.history.snapshot_id is the F1 snapshot the run was pinned to."""
    return dump(path, {"report": {"history": {"snapshot_id": snapshot_id, "phase": phase}}})


def make_run(root: Path, f2=None, f3=None, f4=None, folder=FOLDER, f1_key="open", stage="final"):
    """Write <root>/reports/<INC>/incident.json and <root>/runs/<folder>/f{2,3,4}/...; returns (reports, runs, folder)."""
    reports, runs = root / "reports", root / "runs"
    doc = f1_doc(f1_key)
    dump(reports / doc["id"] / "incident.json", doc)
    suffix = ".json" if stage == "final" else ".initial.json"
    base = runs / folder
    base.mkdir(parents=True, exist_ok=True)
    if f2 is not None:
        dump(base / "f2" / f"investigation{suffix}", f2)
    if f3 is not None:
        dump(base / "f3" / f"output{suffix}", f3)
    if f4 is not None:
        dump(base / "f4" / f"output{suffix}", f4)
    return reports, runs, base
