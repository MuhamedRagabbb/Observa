"""Builds real teammate run folders (F1 doc, F2/F3/F4 outputs) in a temp directory."""
import json
from pathlib import Path

from observa_investigation.contracts import InvestigationResult, SignalOutput
from recommendation_agent.agent.contracts import ContractRecommendationOption, RecommendationResult

SAMPLE = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "f1_incident_sample.json")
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
