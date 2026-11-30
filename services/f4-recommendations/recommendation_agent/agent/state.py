"""LangChain state for the F4 tool-calling generation step."""

from langchain.agents import AgentState

from .contracts import CorrelationContext, MemorySearchResult, ProposedOption


class RecommendationAgentState(AgentState, total=False):
    context: CorrelationContext
    memory: MemorySearchResult
    options: list[ProposedOption]

