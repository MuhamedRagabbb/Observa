"""Build the F3 agent and run one F2 investigation through it."""
import json
import os
from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, before_agent, before_model, wrap_model_call
from langchain_core.messages import AIMessage, HumanMessage, messages_from_dict, messages_to_dict
from openai import APIError

from observa_investigation.contracts import SIGNALS
from .model import MODEL, SYSTEM_PROMPT, groq_model
from .state import CorrelationResult, CorrelationState
from .tools import (MemoryLookup, check_memory, collect_supported_observations,
                    collect_unresolved_evidence, get_structured_file, inspect_finding,
                    request_evidence, submit_cause)


class ProviderRequestError(RuntimeError):
    def __init__(self, message: str, status_code: int | None, retryable: bool):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def _excerpt(value: str, limit: int = 160) -> str:
    """Bound supplementary narrative in the model prompt; full F2 findings stay in agent state."""
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _provider_error_message(exc: APIError) -> str:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        detail = body.get("error", body)
        if isinstance(detail, dict):
            message = detail.get("message") or detail.get("type") or detail.get("code")
            if message:
                return str(message)[:600]
    message = getattr(exc, "message", None) or str(exc)
    return " ".join(str(message).split())[:600]


def _saved_turns(transcript: Path | None, opening: HumanMessage) -> list:
    """Turns an earlier attempt completed on these same inputs, else only the opening request."""
    if transcript is None:
        return [opening]
    try:
        saved = messages_from_dict(json.loads(transcript.read_bytes()))
    except (OSError, ValueError, KeyError, TypeError):
        return [opening]  # No usable transcript: start the correlation over.
    if not saved or not isinstance(saved[0], HumanMessage) or saved[0].content != opening.content:
        return [opening]  # The F2 inputs changed since that attempt.
    return saved


def _save_turns(transcript: Path, messages: list):
    temporary = transcript.with_name(transcript.name + ".tmp")
    transcript.parent.mkdir(parents=True, exist_ok=True)
    temporary.write_text(json.dumps(messages_to_dict(messages), ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, transcript)


@wrap_model_call
def require_one_tool(request, handler):
    return handler(request.override(tool_choice="required", model_settings={
        **request.model_settings, "parallel_tool_calls": False,
    }))


@before_model(can_jump_to=["end"])
def finish_after_valid_decision(state, runtime):
    if state.get("result") is not None:
        return {"jump_to": "end"}


def build_graph(memory_lookup: MemoryLookup | None = None, *, model=None, transcript: Path | None = None):
    """With a transcript path, each model call first saves the turns completed so far, and a
    rerun on the same inputs continues from them instead of resending those turns to Groq."""
    @before_model
    def save_turns(state, runtime):
        if transcript is not None:
            _save_turns(transcript, state["messages"])

    @before_agent
    def prepare(state, runtime):
        report = get_structured_file(state["investigation"])
        reports = [report, *[get_structured_file(r) for r in state.get("additional_investigations", [])]]
        if any(r.incident_id != report.incident_id for r in reports):
            raise ValueError("Investigations must belong to one incident.")
        rows = [row for r in reports for row in collect_supported_observations(r)]
        unresolved = [item for r in reports for item in collect_unresolved_evidence(r)]
        history = state.get("history")
        if history:
            rows.extend(history.release_findings)
        memory = check_memory(report, memory_lookup)
        # The model cites row numbers. Keep the full hashes and evidence links in
        # state for validation and publication instead of repeating them in the prompt.
        snapshots = {sid: index for index, sid in enumerate(dict.fromkeys([
            *(row.snapshot_id for row in rows),
            *(a.snapshot_id for r in reports for s in SIGNALS
              for a in getattr(r, f"{s}_output").answers),
        ]), 1)}
        context = {
            "incident_id": report.incident_id, "status": report.status,
            "observations": [
                {"row": i, "snapshot": snapshots[row.snapshot_id], "finding_id": row.finding_id,
                 "signal": row.signal, "service": row.service, "claim": row.claim,
                 "relation": row.relation, "support_status": row.support_status}
                for i, row in enumerate(rows, 1)
            ],
            "incident_history": {
                "opening_alert": history.opening_alert.model_dump() if history.opening_alert else None,
                "opening_snapshot": snapshots.get(history.first_snapshot),
                "phase": history.phase, "first_observed_at": history.first_observed_at,
                "resolved_at": history.resolved_at, "affected_services": history.affected_services,
                "peaks": [p.model_dump(exclude={"evidence_id"}) for p in history.peaks],
                "dependencies": [d.model_dump(include={"caller", "callee", "signal"})
                                 for d in history.dependencies],
            } if history else None,
            "investigations": [], "history": memory,
            "unresolved_evidence": [item.model_dump() for item in unresolved],
        }
        for r in reports:
            findings = [f for s in SIGNALS for f in getattr(r, f"{s}_output").findings]
            context["investigations"].append({
                "signals": {s: getattr(r, f"{s}_output").status for s in SIGNALS},
                "missing_evidence": [g.model_dump() for g in r.missing_evidence],
                # Evidence IDs and long snapshot IDs remain in the F2 report and tool state.
                # F3 cites numbered observation rows, so repeating those identifiers in every
                # answer only inflates the model request without adding usable evidence.
                "follow_up_answers": [
                    {"signal": a.signal, "snapshot": snapshots[a.snapshot_id],
                     "question": a.question, "answer": _excerpt(a.answer)}
                    for s in SIGNALS for a in getattr(r, f"{s}_output").answers
                ],
                "inferences": [f.model_dump(include={"finding_id", "service", "claim", "signal_type"})
                               for f in findings if f.claim_kind == "inference"],
                "limitations": [_excerpt(item) for item in dict.fromkeys(
                    f.uncertainty for f in findings if f.uncertainty)],
            })
        opening = HumanMessage(content=json.dumps(context, ensure_ascii=False, separators=(",", ":")))
        turns = _saved_turns(transcript, opening)
        return {"investigation": report, "observations": rows,
                "unresolved_evidence": unresolved, "memory": memory, "messages": turns,
                # Saved turns already used part of the five-call budget.
                "run_model_call_count": sum(isinstance(m, AIMessage) for m in turns)}

    return create_agent(
        model=model if model is not None else groq_model(),
        tools=[inspect_finding, submit_cause, request_evidence],
        system_prompt=SYSTEM_PROMPT,
        state_schema=CorrelationState,
        middleware=[prepare, finish_after_valid_decision, ModelCallLimitMiddleware(run_limit=5),
                    save_turns, require_one_tool],
        name="correlation_agent",
    )


def correlate(investigation, memory_lookup: MemoryLookup | None = None, *,
              history=None, additional_investigations=(), transcript=None) -> CorrelationResult:
    try:
        inputs = {"investigation": investigation, "additional_investigations": list(additional_investigations)}
        if history is not None:
            inputs["history"] = history
        state = build_graph(memory_lookup, transcript=transcript).invoke(inputs)
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        retryable = status is None or status >= 500 or status in (408, 409, 425, 429)
        detail = _provider_error_message(exc)
        raise ProviderRequestError(
            f"Groq {MODEL}: {type(exc).__name__}" +
            (f" (HTTP {status})" if status else "") + f": {detail}",
            status_code=status, retryable=retryable,
        ) from None
    if "result" not in state:
        raise RuntimeError("Groq did not produce a valid correlation decision within five turns.")
    return state["result"]
