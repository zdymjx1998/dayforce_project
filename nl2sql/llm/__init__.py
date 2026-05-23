"""LLM client factory (LLD §3)."""

from __future__ import annotations

from nl2sql.config import LLM_TEMPERATURE, LLM_TIMEOUT_SECONDS, Config
from nl2sql.entity.exceptions import ConfigError
from nl2sql.llm.base import LLMClient


def build_llm_client(config: Config) -> LLMClient:
    """Map ``config.LLM_PROVIDER`` to an implementation. Unknown provider → ``ConfigError``."""
    if config.LLM_PROVIDER == "openai":
        from nl2sql.llm.openai_client import OpenAIClient

        return OpenAIClient(
            api_key=config.OPENAI_API_KEY,
            model=config.OPENAI_MODEL,
            temperature=LLM_TEMPERATURE,
            timeout_seconds=LLM_TIMEOUT_SECONDS,
        )
    raise ConfigError(f"Unknown LLM_PROVIDER: {config.LLM_PROVIDER!r}")


__all__ = ["build_llm_client", "LLMClient"]
