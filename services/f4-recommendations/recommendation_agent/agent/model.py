"""Groq model configuration for the F4 recommendation agent."""

from .llm import LLMClient, LLMProviderError


MODEL = "openai/gpt-oss-120b"


def groq_model():
    """Return the configured LangChain chat model used by F3-style tool calling."""
    client = LLMClient.from_env()
    if client is None:  # pragma: no cover - from_env() raises unless optional=True
        raise LLMProviderError("No LLM provider is configured.", retryable=False)
    return client._chat

