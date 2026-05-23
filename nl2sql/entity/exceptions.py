"""Typed exception hierarchy (LLD §11 / HLD §11).

All application errors derive from ``NL2SQLError`` so the console loop can
catch the family and map each concrete type to a distinct user message.
"""


class NL2SQLError(Exception):
    """Root of the application exception hierarchy."""


class ConfigError(NL2SQLError):
    """Invalid or missing configuration. Raised at startup; the app exits."""


class InputValidationError(NL2SQLError):
    """User input failed the input-legality check (too long / disallowed content)."""


class UnanswerableQuestionError(NL2SQLError):
    """The LLM signalled ``NO_SQL`` — the question cannot be answered."""


class SQLValidationError(NL2SQLError):
    """Generated SQL failed allowlist validation after all retries."""


class QueryExecutionError(NL2SQLError):
    """The validated SQL failed to execute against the database."""


class GuardrailViolationError(NL2SQLError):
    """A result row violated the department guardrail (Layer 5 breach)."""


class LLMError(NL2SQLError):
    """The LLM provider call failed (network / provider error)."""
