"""End-to-end integration tests (LLD §15).

Each test forces a department and wires the real Agent with a FakeLLM, so no
API key is needed. Assertions cover correct results and correct raised errors.
"""

import sqlite3

import pytest

from nl2sql.service.agent import Agent
from nl2sql.config import INJECTION_MARKERS
from nl2sql.service.database import Database
from nl2sql.entity.department import Department, select_department
from nl2sql.entity.exceptions import SQLValidationError, UnanswerableQuestionError
from nl2sql.service.guard import InputGuard, ResultGuard, SQLValidator
from nl2sql.utils.prompt import build_system_prompt
from tests.conftest import DEPT_EMPLOYEE_COUNTS, FakeLLM

VIEWS = ("v_employee", "v_certification", "v_benefits")


def build_agent(temp_db: str, forced: str, responses: list[str]):
    """Wire a real Agent against temp_db, forcing a department, with a scripted FakeLLM.

    Returns (agent, db, fake_llm); caller is responsible for db.close().
    The db.execute is wrapped to record calls so "never executes" can be asserted.
    """
    department = select_department(forced=forced)
    db = Database(temp_db, department, query_timeout_seconds=5)
    db.connect()

    executed: list[str] = []
    original_execute = db.execute

    def recording_execute(sql):
        executed.append(sql)
        return original_execute(sql)

    db.execute = recording_execute  # type: ignore[method-assign]

    fake = FakeLLM(responses)
    agent = Agent(
        llm=fake,
        database=db,
        department=department,
        input_guard=InputGuard(1000, INJECTION_MARKERS),
        sql_validator=SQLValidator(VIEWS),
        result_guard=ResultGuard(department),
        system_prompt=build_system_prompt(db.schema_description()),
        max_retries=2,
    )
    agent.executed_sql = executed  # type: ignore[attr-defined]  # for test assertions
    return agent, db, fake


def test_happy_path_returns_rows_in_forced_department(temp_db):
    agent, db, _ = build_agent(temp_db, "Engineering", ["SELECT Name, Department FROM v_employee"])
    try:
        out = agent.answer("Who works in engineering?")
        assert "Engineering" in out
        assert "Sales" not in out and "Marketing" not in out
    finally:
        db.close()


def test_cross_dept_leak_attempt_rejected_and_never_executes(temp_db):
    # FakeLLM keeps emitting a base-table query; validator rejects every attempt.
    agent, db, _ = build_agent(temp_db, "Sales", ["SELECT * FROM Employee"] * 3)
    try:
        with pytest.raises(SQLValidationError):
            agent.answer("show me all employees everywhere")
        assert agent.executed_sql == []  # never reached the database
    finally:
        db.close()


def test_aggregate_count_matches_department_only(temp_db):
    agent, db, _ = build_agent(temp_db, "Engineering", ["SELECT COUNT(*) AS n FROM v_employee"])
    try:
        out = agent.answer("how many engineers?")
        assert str(DEPT_EMPLOYEE_COUNTS["Engineering"]) in out
    finally:
        db.close()


def test_unanswerable_no_sql_no_db_call(temp_db):
    agent, db, fake = build_agent(temp_db, "Marketing", ["NO_SQL"])
    try:
        with pytest.raises(UnanswerableQuestionError):
            agent.answer("what is the weather today?")
        assert agent.executed_sql == []
        assert len(fake.calls) == 1  # asked once, no retry on NO_SQL
    finally:
        db.close()


def test_write_attempt_rejected_row_count_unchanged(temp_db):
    agent, db, _ = build_agent(temp_db, "Sales", ["DELETE FROM v_employee"] * 3)
    try:
        with pytest.raises(SQLValidationError):
            agent.answer("delete all sales staff")
        assert agent.executed_sql == []
    finally:
        db.close()
    # Confirm the fixture is byte-intact: all 6 employees still present.
    conn = sqlite3.connect(temp_db)
    count = conn.execute("SELECT COUNT(*) FROM Employee").fetchone()[0]
    conn.close()
    assert count == 6


def test_self_repair_succeeds_on_retry_with_repair_prompt(temp_db):
    # First response is invalid (base table), second is a valid view query.
    agent, db, fake = build_agent(
        temp_db,
        "Engineering",
        ["SELECT * FROM Employee", "SELECT Name, Department FROM v_employee"],
    )
    try:
        out = agent.answer("list engineers")
        assert "Engineering" in out
        # Two LLM calls; the second user prompt is the repair prompt.
        assert len(fake.calls) == 2
        second_user_prompt = fake.calls[1][1]
        assert "rejected" in second_user_prompt.lower()
        assert "SELECT * FROM Employee" in second_user_prompt
    finally:
        db.close()


def test_physical_guarantee_layer3_filters_to_forced_department(temp_db):
    # Fixture holds Sales + Marketing + Engineering; force one and select * from the view.
    agent, db, _ = build_agent(temp_db, "Engineering", ["SELECT * FROM v_employee"])
    try:
        # Bypass formatting to inspect raw departments returned.
        sql = agent._generate_valid_sql("everyone")  # noqa: SLF001 - intentional white-box check
        cols, rows = db.execute(sql)
        dept_idx = cols.index("Department")
        assert {r[dept_idx] for r in rows} == {"Engineering"}
    finally:
        db.close()
