"""All guardrails (LLD §6).

Three responsibilities, one module: input legality (HLD Step 3),
SQL allowlist validation (Layer 3), and result validation (Layer 5).
"""

from __future__ import annotations

import unicodedata

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from nl2sql.entity.department import Department
from nl2sql.entity.exceptions import (
    GuardrailViolationError,
    InputValidationError,
    SQLValidationError,
)

# Control characters tolerated inside otherwise-clean input.
_ALLOWED_CONTROL = {"\t", "\n", "\r"}

# Expression types that must never appear anywhere in the parse tree.
_FORBIDDEN_NODES: tuple[type, ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Pragma,
    exp.Command,  # catch-all for ATTACH/VACUUM/etc. sqlglot can't model precisely
)

# Top-level statement types that are acceptable read-only queries.
_QUERY_NODES: tuple[type, ...] = (exp.Select, exp.Union, exp.Intersect, exp.Except)


class InputGuard:
    """Input hygiene check up
    Check up if user's input is legit only
    """

    def __init__(self, max_input_length: int, injection_markers: tuple[str, ...]):
        self._max_length = max_input_length
        self._markers = tuple(m.lower() for m in injection_markers)

    def check(self, text: str) -> str:
        """Trim and validate input. Returns cleaned text; raises ``InputValidationError``.

        Empty input is *not* an error here — the console loop re-prompts on blank.
        """
        cleaned = text.strip()
        if len(cleaned) > self._max_length:
            raise InputValidationError(
                f"Your question exceeds the maximum length of {self._max_length} characters."
            )
        for ch in cleaned:
            if ch not in _ALLOWED_CONTROL and unicodedata.category(ch) == "Cc":
                raise InputValidationError("Your question contains disallowed control characters.")
        lowered = cleaned.lower()
        for marker in self._markers:
            if marker in lowered:
                raise InputValidationError("Your question contains disallowed content.")
        return cleaned


class SQLValidator:
    """SQL allowlist validation.
    Check the SQL generated is a valid SQL statement
    """

    def __init__(self, view_names: tuple[str, ...]):
        self._allowlist = {v.lower() for v in view_names}

    def validate(self, sql: str) -> str:
        """Validate SQL against the allowlist. Returns normalized SQL or raises."""
        try:
            statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
        except ParseError as exc:
            raise SQLValidationError(f"SQL did not parse: {exc}") from exc

        if len(statements) != 1:
            raise SQLValidationError(
                f"Expected exactly one statement, found {len(statements)}."
            )
        stmt = statements[0]

        if not isinstance(stmt, _QUERY_NODES):
            raise SQLValidationError("Only a single read-only SELECT is allowed.")

        for node_type in _FORBIDDEN_NODES:
            if stmt.find(node_type) is not None:
                raise SQLValidationError("Write/DDL/PRAGMA/ATTACH statements are not allowed.")

        # CTE aliases are table-like references but not real tables; exempt them.
        cte_names = {cte.alias_or_name.lower() for cte in stmt.find_all(exp.CTE)}
        for table in stmt.find_all(exp.Table):
            name = table.name.lower()
            if name in cte_names:
                continue
            if name not in self._allowlist:
                raise SQLValidationError(
                    f"Table {table.name!r} is not allowed; only the views "
                    f"{sorted(self._allowlist)} may be referenced."
                )

        return stmt.sql(dialect="sqlite")


class ResultGuard:
    """Result validation, the final cross-department leakage check."""

    def __init__(self, department: Department):
        self._department = department

    def validate(self, columns: list[str], rows: list[tuple]) -> None:
        """If a ``Department`` column is present, assert every row matches the session.

        Aggregates without a ``Department`` column are skipped (covered by Layers 1–4).
        Raises ``GuardrailViolationError`` on any foreign-department row.
        """
        dept_idx = next(
            (i for i, c in enumerate(columns) if c.lower() == "department"), None
        )
        if dept_idx is None:
            return
        expected = self._department.value
        for row in rows:
            if row[dept_idx] != expected:
                raise GuardrailViolationError(
                    f"Result row department {row[dept_idx]!r} != session department {expected!r}."
                )
