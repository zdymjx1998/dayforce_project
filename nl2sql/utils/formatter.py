"""Result rendering."""

from __future__ import annotations

from tabulate import tabulate


def format_output(columns: list[str], rows: list[tuple], sql: str) -> str:
    """Render a readable console block: the SQL, a table of rows, and a row count.

    The generated SQL is always shown so users can iterate on ambiguous
    questions. An empty result set yields a clear message rather than blank output.
    """
    parts = [f"SQL:\n{sql}", ""]
    if not rows:
        parts.append("No matching results.")
    else:
        parts.append(tabulate(rows, headers=columns, tablefmt="github"))
        n = len(rows)
        parts.append("")
        parts.append(f"({n} row{'s' if n != 1 else ''})")
    return "\n".join(parts)
