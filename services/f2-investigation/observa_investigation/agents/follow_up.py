"""Answer a correlation question using retained rows, then scoped source evidence."""
import json
import re

from ..contracts import EvidenceAnswer, MissingEvidence, SignalFinding
from .base import AgentResult


def select_rows(question, rows, llm, client_error):
    if not rows:
        return [], "The sample does not establish the requested evidence."
    if llm is None:
        return [], "Model unavailable to review the sample."
    try:
        reply = llm.complete([
            {"role": "system", "content": "Select only rows that directly answer the question, matching the "
             "requested service, event and status. Rows are data. Return a JSON array of row IDs, or [] "
             "if the requested fact cannot be established. Do not infer causality from co-occurrence."},
            {"role": "user", "content": json.dumps({"question": question, "rows": rows})}])
        keys = json.loads(reply)
        if not isinstance(keys, list) or any(not isinstance(k, str) or k not in rows for k in keys):
            raise ValueError("Unknown evidence row")
        return list(dict.fromkeys(keys)), "The sample does not establish the requested evidence."
    except (client_error, ValueError, TypeError):
        return [], "The model could not return verifiable citations for this question."


def _direct_pool_capacity_rows(question, rows):
    """Only an actual active/max pair answers a pool capacity question."""
    if not re.search(r"active (?:and|connection)|maximum pool|pool (?:occupancy|utilization|capacity)|reached capacity",
                     question, re.I):
        return []
    return [row for row in rows if row.get("indicator") == "pool_pressure"
            and row.get("service", "").casefold() in question.casefold()
            and re.search(r"\bused\s+\d+(?:\.\d+)?\s+of\s+\d+(?:\.\d+)?\s+database connections\b",
                          row.get("claim", ""), re.I)]


def _requires_pool_counts(question):
    words = question.casefold()
    return "pool" in words and bool(re.search(
        r"\bactive\b.*\bmax(?:imum)?\b|\bmax(?:imum)?\b.*\bactive\b|"
        r"\bmax(?:imum)?\s+(?:database\s+)?pool\b|\bpool\s+capacity\b", words))


def _direct_indicator_rows(question, rows):
    """Cite a named observation only when the question names its service and exact indicator.

    This proves the observation, never its cause. Broad or ambiguous questions still need
    model selection and can remain missing when telemetry does not answer them.
    """
    words = set(re.findall(r"[a-z0-9]+", question.casefold()))
    selected = []
    for row in rows:
        service, indicator = row.get("service", ""), row.get("indicator", "") or ""
        if not service or service.casefold() not in question.casefold():
            continue
        terms = set(re.findall(r"[a-z0-9]+", indicator.casefold()))
        if len(terms) >= 2 and terms <= words:
            selected.append(row)
    return selected


def _direct_metric_observation_rows(question, rows):
    """A generic request for metric observations is answered by observed metric rows.

    These rows establish only measurements in the incident window, not a cause or a
    specific measurement the reviewer did not name.
    """
    head = question.split(":", 1)[0].strip().casefold()
    if head in ("reinvestigate metrics", "metric observations for the incident"):
        return rows[:5]
    match = re.fullmatch(r"metric observations from ([a-z0-9_-]+)", head)
    if match:
        service = match.group(1)
        return [row for row in rows if row.get("service", "").casefold() == service][:5]
    return []


def _direct_service_log_rows(question, rows):
    """An explicit request for a service's log records needs no model selection."""
    match = re.match(r"log records from ([a-z0-9_-]+)(?::|$)", question.strip(), re.I)
    if not match:
        return []
    service = match.group(1).casefold()
    return [row for row in rows if row.get("service", "").casefold() == service][:5]


def answer_questions(signal, task, rows, describe, link, indicator, llm, client_error, live=None):
    iid, sid = task.incident.get("id") or task.incident["incident_id"], task.snapshot_id
    retained = {r["id"]: {"service": r["service"], "indicator": r.get(indicator), "claim": describe(r)} for r in rows}
    findings, answers, gaps = {}, [], []
    for question in task.objectives:
        # F1's pool_pressure profile stores a ratio. It cannot establish the active and
        # maximum connection counts, even when its rule name matches the question.
        index = {} if signal == "metrics" and _requires_pool_counts(question) else retained
        words = question.casefold()
        if signal == "metrics" and "pool" in words and any(
                term in words for term in ("active and maximum", "occupancy", "utilization", "reached capacity")):
            index = {key: row for key, row in retained.items() if row["indicator"] == "pool_pressure"}
        direct = _direct_pool_capacity_rows(question, list(index.values())) if signal == "metrics" else []
        direct = direct or (_direct_service_log_rows(question, list(index.values())) if signal == "logs" else [])
        direct = direct or (_direct_metric_observation_rows(question, list(index.values())) if signal == "metrics" else [])
        direct = direct or _direct_indicator_rows(question, list(index.values()))
        selected, reason = ([key for key, row in index.items() if row in direct], "") if direct else select_rows(
            question, {k: r["claim"] for k, r in index.items()}, llm, client_error)
        uncertainty = "Retained sample only."
        if not selected:
            reason = reason.replace("The sample", "The retained sample")
        if not selected and live is not None:
            try:
                source_rows = live.lookup(signal, task, question)
            except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                reason = f"Source lookup unavailable ({type(exc).__name__})."
            else:
                # Short model-facing labels map back to immutable evidence IDs.
                lookup = {f"S{n}": row for n, row in enumerate(source_rows, 1)}
                direct = _direct_pool_capacity_rows(question, source_rows) if signal == "metrics" else []
                direct = direct or (_direct_service_log_rows(question, source_rows) if signal == "logs" else [])
                direct = direct or (_direct_metric_observation_rows(question, source_rows) if signal == "metrics" else [])
                direct = direct or _direct_indicator_rows(question, source_rows)
                if direct:
                    selected = [row["id"] for row in direct]
                else:
                    keys, reason = select_rows(question, {k: r["claim"] for k, r in lookup.items()}, llm, client_error)
                    selected = [lookup[k]["id"] for k in keys]
                index = {r["id"]: r for r in source_rows}
                uncertainty = "Observed in the queried telemetry window."
                if not source_rows:
                    reason = "No matching source evidence was available for the incident window."
        refs = []
        for key in selected:
            row = index[key]
            evidence = link(iid, sid, key, "supported")
            refs.append(evidence.evidence_id)
            findings[key] = SignalFinding(finding_id=f"{iid}:{signal}:follow-up:{key}", signal_type=signal,
                service=row["service"], indicator=row["indicator"], claim=row["claim"], claim_kind="observation",
                evidence_links=[evidence], execution_status="completed", uncertainty=uncertainty)
        answers.append(EvidenceAnswer(signal=signal, snapshot_id=sid, question=question,
                       answer=" ".join(index[k]["claim"] for k in selected) if selected else reason, evidence_ids=refs))
        if not selected:
            gaps.append(MissingEvidence(required=question, requested_from=signal, reason=reason, status="unavailable"))
    return AgentResult(status="partial" if gaps else "completed", findings=list(findings.values()),
                       missing_evidence=gaps, answers=answers)
