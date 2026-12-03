"""Watch completed F3 outputs and publish F4 recommendations once per input revision."""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from observa.f5_memory.service import IncidentMemory
from recommendation_agent import (
    F1ReportEvidenceResolver, RecommendationState, build_correlation_context,
    f5_memory_lookup, rank_recommendation, recommend_with_state, render_markdown,
    to_contract_result, validate_recommendation_evidence,
)

REPORTS = Path(os.getenv("F1_REPORTS_DIR", "/reports"))
RUNS = Path(os.getenv("F3_RUNS_DIR", "/runs"))
MEMORY = Path(os.getenv("OBSERVA_MEMORY_DB", "/memory/incident-memory-v3.sqlite3"))
USE_LLM = os.getenv("F4_USE_LLM", "1") == "1"
VALIDATION_REVISION = 2


def publish(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        stream.write(text)
    # NamedTemporaryFile creates 0600; run files are read by other services' users (review-ingest is uid 10001).
    os.chmod(stream.name, 0o644)
    Path(stream.name).replace(path)


def record_activity(target: Path, phase: str, status: str, *, reason: str | None = None) -> None:
    """Publish only safe, fixed status codes; never expose LLM output or exception text."""
    if phase not in ("initial", "final") or status not in ("running", "completed", "retrying"):
        raise ValueError("Invalid F4 activity state")
    if reason is not None and reason not in ("rate_limit", "request_too_large", "authentication", "temporary_error"):
        raise ValueError("Invalid F4 activity reason")
    path = target / f"activity.{phase}.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            entries = []
    except (OSError, ValueError):
        entries = []
    if entries and entries[-1].get("status") == status:
        return
    entry = {"stage": "f4", "status": status, "at": datetime.now(timezone.utc).isoformat()}
    if status == "retrying" and reason is not None:
        entry["reason"] = reason
    entries = (entries + [entry])[-30:]
    try:
        publish(path, json.dumps(entries))
    except OSError:
        pass  # Activity must not stop recommendations.


def process(source: Path) -> bool:
    data = source.read_bytes()
    payload = json.loads(data)
    folder = source.parent.parent.name
    iid = payload.get("incident_id", "")
    if folder != iid and not folder.startswith(iid + "-"):
        raise ValueError(f"F3 output identity mismatch: {source}")
    initial = source.parent / "output.initial.json"
    opening = source.name == "output.initial.json" or (initial.is_file() and data == initial.read_bytes())
    state_source = source.parent / ".state" / ("correlation.initial.json" if opening else "correlation.json")
    state_data = state_source.read_bytes() if state_source.is_file() else None
    revision = hashlib.sha256(data + (state_data or b"")).hexdigest()
    suffix = ".initial" if source.name == "output.initial.json" else ""
    target = source.parent.parent / "f4"
    phase = "initial" if opening else "final"
    stamp = target / f"input{suffix}.json"
    previous = json.loads(stamp.read_text(encoding="utf-8")) if stamp.is_file() else {}
    if previous.get("sha256") == revision and previous.get("validation_revision") == VALIDATION_REVISION:
        return False
    if opening and not suffix:
        prior = target / "input.initial.json"
        if not prior.is_file():
            return False  # Wait for the initial result; do not double the LLM requests.
        if json.loads(prior.read_text(encoding="utf-8")).get("sha256") == revision:
            for name in ("output.json", "output.md", "state.json"):
                source_name = name.replace(".", ".initial.", 1)
                publish(target / name, (target / source_name).read_text(encoding="utf-8"))
            publish(stamp, json.dumps({"sha256": revision, "f3_output": source.name,
                                       "validation_revision": VALIDATION_REVISION}) + "\n")
            return True
    state = json.loads(state_data) if state_data else None
    services = (state or {}).get("report", {}).get("history", {}).get("affected_services", [])
    mapping = {eid: row.get("service", "") for row in (state or {}).get("correlated_findings", []) for eid in row.get("evidence_ids", [])}
    resolver = F1ReportEvidenceResolver(REPORTS, payload["incident_id"],
                                        follow_up_dir=source.parent.parent / "f2" / "follow-up-evidence",
                                        fallback_services=services, service_by_evidence_id=mapping)
    saved = target / f"state{suffix}.json"
    if previous.get("sha256") == revision and saved.is_file():
        record_activity(target, phase, "running")
        prior_state = RecommendationState.model_validate_json(saved.read_bytes())
        context = build_correlation_context(payload, f3_state=state)
        validations = validate_recommendation_evidence(prior_state.recommendation_options, context, resolver=resolver)
        ranked, top, details, status = rank_recommendation(prior_state.recommendation_options, validations, context)
        warnings = [w for w in prior_state.warnings if not w.startswith("No remediation action could be validated")]
        if status == "inconclusive" and context.status != "failed":
            warnings.append("No remediation action could be validated from current F3 evidence.")
        internal = prior_state.model_copy(update={
            "validation_results": validations, "ranked_recommendation_ids": ranked,
            "selected_recommendations": list(ranked), "top_recommendation_id": top,
            "ranking_details": details, "agent_status": status, "warnings": warnings,
        })
        result = to_contract_result(internal)
        publish(target / f"output{suffix}.json", result.model_dump_json(indent=2) + "\n")
        publish(target / f"output{suffix}.md", render_markdown(result, internal))
        publish(saved, internal.model_dump_json(indent=2) + "\n")
        publish(stamp, json.dumps({"sha256": revision, "f3_output": source.name,
                                   "validation_revision": VALIDATION_REVISION}) + "\n")
        print(f"[{payload['incident_id']}] F4 validation refreshed; status={status}", flush=True)
        record_activity(target, phase, "completed")
        return True
    record_activity(target, phase, "running")
    try:
        memory = IncidentMemory(str(MEMORY), read_only=True)
        lookup = f5_memory_lookup(memory)
    except Exception as exc:
        print(f"[{payload['incident_id']}] F5 unavailable for F4: {exc}", flush=True)
        error = exc
        lookup = lambda _iid, _services, _query: (_ for _ in ()).throw(error)
    result, internal = recommend_with_state(payload, f3_state=state, resolver=resolver,
                                            memory_lookup=lookup, use_llm=USE_LLM)
    publish(target / f"output{suffix}.json", result.model_dump_json(indent=2) + "\n")
    publish(target / f"output{suffix}.md", render_markdown(result, internal))
    publish(target / f"state{suffix}.json", internal.model_dump_json(indent=2) + "\n")
    publish(stamp, json.dumps({"sha256": revision, "f3_output": source.name,
                               "validation_revision": VALIDATION_REVISION}) + "\n")
    print(f"[{payload['incident_id']}] F4 status={result.status}; output={target / ('output'+suffix+'.json')}", flush=True)
    record_activity(target, phase, "completed")
    return True


_retry: dict[Path, tuple[int, float]] = {}


def scan() -> int:
    count = 0
    for source in sorted(RUNS.glob("INC-*/f3/output.initial.json")) + sorted(RUNS.glob("INC-*/f3/output.json")):
        attempts, retry_at = _retry.get(source, (0, 0.0))
        if time.monotonic() < retry_at:
            continue
        try:
            count += process(source)
            _retry.pop(source, None)
        except Exception as exc:
            phase = "initial" if source.name == "output.initial.json" else "final"
            message = str(exc).lower()
            reason = ("rate_limit" if "429" in message or "rate limit" in message else
                      "request_too_large" if "413" in message or "too large" in message else
                      "authentication" if "401" in message or "unauthorized" in message else
                      "temporary_error")
            record_activity(source.parent.parent / "f4", phase, "retrying", reason=reason)
            attempts += 1
            delay = min(30 * (2 ** min(attempts - 1, 3)), 240)
            _retry[source] = (attempts, time.monotonic() + delay)
            detail = " ".join(str(exc).split())[:400]
            print(f"F4 waiting on {source}: {type(exc).__name__}: {detail}; retry in {delay}s", flush=True)
    return count


if __name__ == "__main__":
    while True:
        scan()
        time.sleep(5)
