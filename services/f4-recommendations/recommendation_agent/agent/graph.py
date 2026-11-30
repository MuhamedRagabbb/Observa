"""F3-style LangChain agent graph for F4 option generation."""

from __future__ import annotations

import json

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    before_agent,
    before_model,
    wrap_model_call,
)
from langchain_core.messages import HumanMessage
from openai import APIError

from .contracts import CorrelationContext, MemorySearchResult
from .generator import SYSTEM_PROMPT
from .llm import LLMProviderError
from .model import groq_model
from .state import RecommendationAgentState
from .tools import submit_recommendations


SYSTEM_PROMPT_F4 = SYSTEM_PROMPT + """

Call exactly one tool per turn. SubmitRecommendations must be called to finish.
The tool call is the structured response; do not return JSON text. Its option fields
follow the option schema in the tool definition; recommendation IDs are assigned for you.
Use current F3 evidence IDs exactly as provided. Historical F5 material is context only;
never cite it as current evidence. If F3 is inconclusive or has no leading candidate,
submit only evidence-grounded verification/investigation options, or an empty list.
Do not claim that an action was executed. The downstream validator and ranker determine
which options are supported and their order; do not assign scores or validation results.
"""


@wrap_model_call
def require_one_tool(request, handler):
    return handler(request.override(tool_choice="required", model_settings={
        **request.model_settings, "parallel_tool_calls": False,
    }))


@before_model(can_jump_to=["end"])
def finish_after_submission(state, runtime):
    if state.get("options") is not None:
        return {"jump_to": "end"}


def build_graph(*, model=None):
    @before_agent
    def prepare(state, runtime):
        context: CorrelationContext = state["context"]
        memory: MemorySearchResult = state["memory"]
        payload = {
            "incident_id": context.incident_id,
            "correlation_run_id": context.correlation_run_id,
            "status": context.status,
            "leading_candidate_id": context.leading_candidate_id,
            "root_cause_candidates": [item.model_dump(mode="json") for item in context.root_cause_candidates],
            "observations": [item.model_dump(mode="json") for item in context.observations],
            "missing_evidence": [item.model_dump(mode="json") for item in context.missing_evidence],
            "unresolved_evidence_ids": context.unresolved_evidence_ids,
            "affected_services": context.affected_services,
            "dependencies": context.dependencies,
            "opening_alert": context.opening_alert,
            "memory": memory.model_dump(mode="json"),
        }
        return {"messages": [HumanMessage(content=json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")))]}

    return create_agent(
        model=model if model is not None else groq_model(),
        tools=[submit_recommendations],
        system_prompt=SYSTEM_PROMPT_F4,
        state_schema=RecommendationAgentState,
        middleware=[prepare, finish_after_submission, ModelCallLimitMiddleware(run_limit=5),
                    require_one_tool],
        name="recommendation_agent",
    )


def generate_options(context: CorrelationContext, memory: MemorySearchResult,
                     *, model=None):
    try:
        state = build_graph(model=model).invoke({"context": context, "memory": memory})
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        retryable = status is None or status >= 500 or status in (408, 409, 425, 429)
        body = getattr(exc, "body", None)
        detail = body.get("error", {}).get("message") if isinstance(body, dict) else None
        detail = detail or getattr(exc, "message", None) or str(exc)
        detail = " ".join(str(detail).split())[:600]
        raise LLMProviderError(
            f"Groq {getattr(model, 'model_name', 'recommendation model')}: "
            f"{type(exc).__name__}{f' (HTTP {status})' if status else ''}: {detail}",
            status_code=status,
            retryable=retryable,
        ) from None
    if "options" not in state:
        raise RuntimeError("Groq did not submit recommendations within five turns.")
    return state["options"]

