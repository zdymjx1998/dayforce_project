"""Database layer (LLD §5).

Owns the read-only connection (Layer 1), the department-filtered temp views
(Layer 4), schema introspection for the prompt, and query execution.
"""

from __future__ import annotations

import sqlite3
import time

from nl2sql.entity.department import Department
from nl2sql.entity.exceptions import QueryExecutionError

# Column projections for each temp view. The cert/benefits views expose the
# joined Employee ``Department`` so the result guard (Layer 5) can validate
# every view uniformly (LLD §5 design notes).
_VIEW_DEFS: dict[str, str] = {
    "v_employee": (
        "CREATE TEMP VIEW v_employee AS "
        "SELECT EmployeeId, Name, Department, Role, EmploymentStartDate, "
        "SalaryAmount, YearlyBonusAmount "
        "FROM Employee WHERE Department = '{dept}'"
    ),
    "v_certification": (
        "CREATE TEMP VIEW v_certification AS "
        "SELECT c.CertificationId, c.EmployeeId, c.CertificationName, "
        "c.DateAchieved, e.Department "
        "FROM Certification c JOIN Employee e ON c.EmployeeId = e.EmployeeId "
        "WHERE e.Department = '{dept}'"
    ),
    "v_benefits": (
        "CREATE TEMP VIEW v_benefits AS "
        "SELECT b.BenefitId, b.EmployeeId, b.BenefitsPackage, b.RemainingBalance, "
        "e.Department "
        "FROM Benefits b JOIN Employee e ON b.EmployeeId = e.EmployeeId "
        "WHERE e.Department = '{dept}'"
    ),
}


class Database:
    """A read-only SQLite session pinned to one department via temp views."""

    def __init__(self, db_path: str, department: Department, query_timeout_seconds: int = 5):
        self._db_path = db_path
        self._department = department
        self._query_timeout = query_timeout_seconds
        self._conn: sqlite3.Connection | None = None
        self._deadline: float | None = None

    def connect(self) -> None:
        """Open the read-only connection (Layer 1), create temp views, install timeout.

        Opening in ``mode=ro`` and building the temp views here also acts as a
        startup smoke test for the read-only + temp-view combination.
        """
        uri = f"file:{self._db_path}?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.OperationalError as exc:
            raise QueryExecutionError(f"Could not open database {self._db_path!r}: {exc}") from exc
        conn.row_factory = sqlite3.Row
        self._conn = conn
        self._install_timeout()
        self._create_views()

    def _install_timeout(self) -> None:
        """Abort runaway queries via SQLite's progress handler (LLD §5)."""
        assert self._conn is not None

        def _on_progress() -> int:
            if self._deadline is not None and time.monotonic() > self._deadline:
                return 1  # non-zero aborts the running statement
            return 0

        # Invoke the handler every N virtual-machine instructions.
        self._conn.set_progress_handler(_on_progress, 1000)

    def _create_views(self) -> None:
        """Create the three department-filtered temp views (Layer 4)."""
        assert self._conn is not None
        dept = self._department.value  # from the enum, never user input → no injection
        for name in ("v_employee", "v_certification", "v_benefits"):
            self._conn.execute(_VIEW_DEFS[name].format(dept=dept))

    def schema_description(self) -> str:
        """Introspect the views and return a text schema block for the prompt (LLD §5/§7)."""
        assert self._conn is not None
        lines: list[str] = []
        for name in ("v_employee", "v_certification", "v_benefits"):
            cols = self._conn.execute(f"PRAGMA table_info({name})").fetchall()
            col_text = ", ".join(f"{c['name']} {c['type']}".strip() for c in cols)
            lines.append(f"{name}({col_text})")
        return "\n".join(lines)

    def execute(self, sql: str) -> tuple[list[str], list[tuple]]:
        """Run validated SQL and return ``(columns, rows)``.

        Wraps SQLite failures (including timeout interrupts) as ``QueryExecutionError``.
        """
        assert self._conn is not None
        self._deadline = time.monotonic() + self._query_timeout
        try:
            cur = self._conn.execute(sql)
            rows = [tuple(r) for r in cur.fetchall()]
            columns = [d[0] for d in cur.description] if cur.description else []
            return columns, rows
        except sqlite3.Error as exc:
            raise QueryExecutionError(str(exc)) from exc
        finally:
            self._deadline = None

    def close(self) -> None:
        """Close the connection; temp views vanish with it."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
