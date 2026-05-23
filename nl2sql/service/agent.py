"""Agent orchestrator (LLD §9): pipeline wiring + retry loop."""

from __future__ import annotations

import logging
import re

from nl2sql.service.database import Database
from nl2sql.entity.department import Department
from nl2sql.entity.exceptions import (
    GuardrailViolationError,
    SQLValidationError,
    UnanswerableQuestionError,
)
from nl2sql.utils.formatter import format_output
from nl2sql.service.guard import InputGuard, ResultGuard, SQLValidator
from nl2sql.llm.base import LLMClient
from nl2sql.utils.prompt import build_repair_prompt, build_system_prompt, build_user_prompt

_NO_SQL = "NO_SQL"
# Strip a single leading/trailing markdown code fence (```sql ... ```).
_FENCE = re.compile(r"^```[a-zA-Z]*\n?|\n?```$")

logger = logging.getLogger("nl2sql.agent")


def _clean_response(text: str) -> str:
    """Strip markdown fences and surrounding whitespace from raw LLM text."""
    cleaned = text.strip()
    cleaned = _FENCE.sub("", cleaned)
    return cleaned.strip()


class Agent:
    """Runs input guard → generate-valid-SQL (with retries) → execute → result guard → format."""

    def __init__(
        self,
        llm: LLMClient,
        database: Database,
        department: Department,
        input_guard: InputGuard,
        sql_validator: SQLValidator,
        result_guard: ResultGuard,
        system_prompt: str,
        max_retries: int,
    ):
        self._llm = llm
        self._db = database
        self._department = department
        self._input_guard = input_guard
        self._sql_validator = sql_validator
        self._result_guard = result_guard
        self._system_prompt = system_prompt
        self._max_retries = max_retries

    def answer(self, question: str) -> str:
        """Run the full pipeline and return a formatted block. Raises typed errors."""
        cleaned = self._input_guard.check(question)
        logger.info("user query: %s", cleaned)

        sql = self._generate_valid_sql(cleaned)
        logger.info("validated SQL: %s", sql)

        columns, rows = self._db.execute(sql)
        try:
            self._result_guard.validate(columns, rows)
        except GuardrailViolationError:
            logger.error("RESULT GUARDRAIL VIOLATION for SQL: %s", sql)
            raise
        logger.info("status: success (%d rows)", len(rows))
        return format_output(columns, rows, sql)

    def _generate_valid_sql(self, question: str) -> str:
        """Generate and validate SQL, repairing on failure. 1 + MAX_RETRIES attempts."""
        user_prompt = build_user_prompt(question)
        last_error = ""
        for attempt in range(1 + self._max_retries):
            raw = self._llm.complete(self._system_prompt, user_prompt)
            candidate = _clean_response(raw)
            logger.info("attempt %d generated SQL: %s", attempt + 1, candidate)

            if candidate == _NO_SQL:
                raise UnanswerableQuestionError("LLM returned NO_SQL.")

            try:
                return self._sql_validator.validate(candidate)
            except SQLValidationError as exc:
                last_error = str(exc)
                logger.info("attempt %d validation failed: %s", attempt + 1, last_error)
                user_prompt = build_repair_prompt(question, candidate, last_error)

        logger.info("status: SQL validation failed after %d attempts", 1 + self._max_retries)
        raise SQLValidationError(last_error or "Could not generate valid SQL.")
