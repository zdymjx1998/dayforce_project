"""Unit tests for database.py temp views (LLD §15)."""

import sqlite3

import pytest

from nl2sql.service.database import Database
from nl2sql.entity.department import Department
from nl2sql.entity.exceptions import QueryExecutionError


@pytest.mark.parametrize("dept", list(Department))
def test_each_view_returns_only_selected_department(temp_db, dept):
    db = Database(temp_db, dept, query_timeout_seconds=5)
    db.connect()
    try:
        for view in ("v_employee", "v_certification", "v_benefits"):
            _, rows = db.execute(f"SELECT Department FROM {view}")
            assert all(r[0] == dept.value for r in rows)
    finally:
        db.close()


def test_cert_and_benefits_views_expose_department(temp_db):
    db = Database(temp_db, Department.ENGINEERING, 5)
    db.connect()
    try:
        for view in ("v_certification", "v_benefits"):
            cols, _ = db.execute(f"SELECT * FROM {view}")
            assert "Department" in cols
    finally:
        db.close()


def test_write_attempt_raises_read_only(temp_db):
    db = Database(temp_db, Department.SALES, 5)
    db.connect()
    try:
        with pytest.raises(QueryExecutionError):
            db.execute("INSERT INTO v_employee (Name) VALUES ('x')")
    finally:
        db.close()


def test_temp_views_absent_from_file_after_close(temp_db):
    db = Database(temp_db, Department.SALES, 5)
    db.connect()
    db.close()
    # Re-open the file directly: temp views must not persist on disk.
    conn = sqlite3.connect(temp_db)
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master")]
    conn.close()
    assert "v_employee" not in names
    assert "v_certification" not in names
    assert "v_benefits" not in names
