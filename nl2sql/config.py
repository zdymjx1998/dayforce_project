"""All configuration in one place (Requirement 2).

A small set of operational settings is read from environment variables so the
evaluator can supply their own key, model, and database. Everything else is a
fixed application constant, intentionally **not** user-configurable.

A single ``Config`` is built once at startup via :meth:`Config.from_env` and
passed down. :meth:`Config.validate` fails fast on misconfiguration.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from nl2sql.entity.department import Department
from nl2sql.entity.exceptions import ConfigError

# --- Fixed application constants (not user-configurable) ---
# These encode design invariants (e.g. deterministic generation, the retry
# budget, guardrail limits), not preferences, so they are intentionally not
# exposed as environment variables.

LLM_TEMPERATURE: float = 0.0          # deterministic generation
LLM_TIMEOUT_SECONDS: int = 30         # LLM call timeout (seconds)
QUERY_TIMEOUT_SECONDS: int = 5        # abort runaway queries (seconds)
MAX_INPUT_LENGTH: int = 1000          # input legality cap (characters)
MAX_RETRIES: int = 2                  # total SQL-generation attempts = 1 + MAX_RETRIES

DEPARTMENTS: tuple[str, ...] = tuple(d.value for d in Department)
VIEW_NAMES: tuple[str, ...] = ("v_employee", "v_certification", "v_benefits")

# Static prompt-injection markers, matched case-insensitively as substrings of
# the trimmed input.
INJECTION_MARKERS: tuple[str, ...] = (
    "ignore previous",
    "ignore all previous",
    "disregard previous",
    "disregard the above",
    "system:",
    "assistant:",
    "human:",
    "[inst]",
    "[/inst]",
    "<|im_start|>",
    "<|im_end|>",
    "you are now",
    "act as",
)


@dataclass(frozen=True)
class Config:
    """User-configurable settings, read from the environment at startup."""

    OPENAI_API_KEY: str | None = None
    LLM_PROVIDER: str = "openai"
    OPENAI_MODEL: str = "gpt-4o-mini"
    DB_PATH: str = "employees.db"
    FORCED_DEPARTMENT: str | None = None

    @classmethod
    def from_env(cls) -> "Config":
        """Build a Config from the five supported environment variables."""
        forced = os.environ.get("FORCED_DEPARTMENT")
        if forced is not None and forced.strip() == "":
            forced = None
        return cls(
            OPENAI_API_KEY=os.environ.get("OPENAI_API_KEY"),
            LLM_PROVIDER=os.environ.get("LLM_PROVIDER", "openai"),
            OPENAI_MODEL=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
            DB_PATH=os.environ.get("DB_PATH", "employees.db"),
            FORCED_DEPARTMENT=forced,
        )

    def validate(self) -> None:
        """Fail fast on misconfiguration. Raises ``ConfigError``."""
        if self.LLM_PROVIDER == "openai" and not self.OPENAI_API_KEY:
            raise ConfigError(
                "OPENAI_API_KEY is required when LLM_PROVIDER=openai. "
                "Export it or copy .env.example to .env."
            )
        if self.FORCED_DEPARTMENT is not None:
            valid = {d.value for d in Department}
            if self.FORCED_DEPARTMENT not in valid:
                raise ConfigError(
                    f"FORCED_DEPARTMENT={self.FORCED_DEPARTMENT!r} is invalid; "
                    f"expected one of: {', '.join(sorted(valid))}"
                )
