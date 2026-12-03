"""F4 decision tool. Validation and ranking remain deterministic pipeline stages."""

from pydantic import BaseModel, Field
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import ToolMessage
from langgraph.types import Command

from .contracts import ActionType, ProposedOption, RiskLevel, UrgencyLevel
from .generator import _stable_rec_id


class RecommendationProposal(BaseModel):
    """Model-authored recommendation fields; IDs are assigned deterministically by the tool."""

    action: str
    action_type: ActionType
    target_service: str | None = None
    candidate_id: str | None = None
    expected_impact: str
    risk_or_caveat: str | None = None
    urgency: UrgencyLevel = "medium"
    risk_level: RiskLevel = "medium"
    cited_evidence_ids: list[str] = Field(default_factory=list)
    rationale: str
    historical_reference_ids: list[str] = Field(default_factory=list)


@tool("SubmitRecommendations")
def submit_recommendations(options: list[RecommendationProposal], runtime: ToolRuntime) -> Command:
    """Submit the complete set of evidence-grounded remediation, verification, or investigation options."""
    context = runtime.state["context"]
    is_inconclusive = context.status == "inconclusive" or context.leading_candidate_id is None
    normalized = [
        ProposedOption(
            recommendation_id=_stable_rec_id(
                context.incident_id,
                option.action_type,
                option.target_service,
                option.action,
            ),
            **option.model_dump(),
        )
        for option in options
        if not (is_inconclusive and option.action_type == "remediation")
    ]
    receipt = ToolMessage(content=f"Submitted {len(normalized)} recommendation options.",
                          tool_call_id=runtime.tool_call_id)
    return Command(update={"options": normalized, "messages": [receipt]})

