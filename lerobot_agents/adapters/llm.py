"""Chat-model factory (LangChain).

Isolated here so the rest of the orchestration layer doesn't hard-code a
provider. Swap providers via :class:`~lerobot_agents.config.LLMConfig` /
environment variables without touching agent code.
"""

from __future__ import annotations

from ..config import LLMConfig


def make_llm(config: LLMConfig):
    """Build a LangChain chat model from an :class:`LLMConfig`.

    Uses ``langchain.chat_models.init_chat_model`` so any supported provider
    (``openai``, ``anthropic``, ``ollama``, ...) works given the matching
    integration package is installed and credentials are set.
    """
    from langchain.chat_models import init_chat_model

    return init_chat_model(
        config.model,
        model_provider=config.provider,
        temperature=config.temperature,
    )
