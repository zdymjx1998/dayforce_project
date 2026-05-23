"""Prompt construction (LLD §7). Pure functions, no state.

The schema text comes from ``Database.schema_description()`` and mentions only
the views, structurally steering the LLM away from base tables.
"""

from __future__ import annotations

_NO_SQL = "NO_SQL"


def build_system_prompt(schema_description: str) -> str:
    """System prompt: views-only schema + read-only generation rules."""
    return (
        "You are a SQL generator for a read-only SQLite database. "
        "You are given a fixed set of views. Translate the user's question into "
        "exactly one SQLite SELECT query over those views.\n\n"
        "Available views (the ONLY tables you may reference):\n"
        f"{schema_description}\n\n"
        "Rules:\n"
        "1. Emit exactly one read-only SELECT statement (CTEs via WITH are allowed).\n"
        "2. Reference only the views listed above. Never reference any base table.\n"
        "3. No INSERT, UPDATE, DELETE, DROP, ALTER, PRAGMA, ATTACH, or any write/DDL.\n"
        "4. The query must be valid SQLite.\n"
        f"5. If the question cannot be answered with these views, output the literal "
        f"string {_NO_SQL} and nothing else.\n\n"
        f"Output ONLY the raw SQL statement, or {_NO_SQL}. No prose, no explanation, "
        "no markdown code fences."
    )


def build_user_prompt(question: str) -> str:
    """Wrap the user's natural-language question."""
    return f"Question: {question}"


def build_repair_prompt(question: str, bad_sql: str, error: str) -> str:
    """Repair prompt for retries: prior SQL + the validation reason."""
    return (
        f"Question: {question}\n\n"
        f"Your previous SQL was rejected.\n"
        f"Rejected SQL:\n{bad_sql}\n\n"
        f"Reason: {error}\n\n"
        f"Produce a corrected single read-only SELECT over the allowed views only, "
        f"or output {_NO_SQL} if the question cannot be answered. "
        f"Output ONLY the SQL or {_NO_SQL}, with no prose or markdown."
    )
