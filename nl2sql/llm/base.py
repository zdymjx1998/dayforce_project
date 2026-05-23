"""Provider-agnostic LLM interface (LLD §3 / Requirement 1)."""

from __future__ import annotations

from abc import ABC, abstractmethod


class LLMClient(ABC):
    """A thin client: turn two prompts into raw model text.

    Prompt construction and response cleaning live outside the client (in the
    agent), so adding a provider means implementing this one method.
    """

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's raw text response. Wrap provider errors as ``LLMError``."""
        raise NotImplementedError
