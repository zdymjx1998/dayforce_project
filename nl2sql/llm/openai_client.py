"""OpenAI implementation of the LLM interface (LLD §3, v1 SDK)."""

from __future__ import annotations

from nl2sql.entity.exceptions import LLMError
from nl2sql.llm.base import LLMClient


class OpenAIClient(LLMClient):
    """``complete()`` via the OpenAI v1 chat-completions API."""

    def __init__(self, api_key: str, model: str, temperature: float, timeout_seconds: int):
        # Imported lazily so tests (which inject a FakeLLM) don't require the SDK.
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, timeout=timeout_seconds)
        self._model = model
        self._temperature = temperature

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                temperature=self._temperature,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
        except Exception as exc:  # provider/network failures → typed error
            raise LLMError(str(exc)) from exc
        return response.choices[0].message.content or ""
