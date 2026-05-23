"""Startup integration tests for the app entrypoint (acceptance criterion #1).

These drive the *real* `app.run()` so the mandatory startup guardrail —
random department selection, logging it, and binding it to the views — is
exercised end-to-end, not just transitively. No API key is needed: the OpenAI
client factory is replaced with a `FakeLLM` and a controlled fixture DB is used.

This complements `test_department.py` (which unit-tests selection logic);
here we verify the entrypoint *wiring*: select → log → guardrail.
"""

import logging

import pytest

from nl2sql import app
from nl2sql.entity.department import Department
from tests.conftest import FakeLLM


def _scripted_input(lines):
    """Return an `input()` replacement that yields `lines` in order, then EOFs out."""
    it = iter(lines)

    def _input(*_args, **_kwargs):
        try:
            return next(it)
        except StopIteration:
            raise EOFError  # the console loop treats EOF as a clean exit

    return _input


def _run_startup(monkeypatch, temp_db, *, forced=None, llm_responses=None, inputs=("exit",)):
    """Invoke the real `app.run()` hermetically and return the injected `FakeLLM`.

    Patches out the only non-hermetic pieces: the real OpenAI client, `.env`
    loading, and the blocking input loop. Everything else (config, department
    selection, logging, DB connect, view creation, agent wiring) runs for real.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")  # let Config.validate() pass
    monkeypatch.setenv("DB_PATH", temp_db)           # use the fixture DB, not employees.db
    if forced is None:
        monkeypatch.delenv("FORCED_DEPARTMENT", raising=False)
    else:
        monkeypatch.setenv("FORCED_DEPARTMENT", forced)

    monkeypatch.setattr(app, "_load_dotenv", lambda: None)  # ignore any local .env
    fake = FakeLLM(list(llm_responses or []))
    monkeypatch.setattr(app, "build_llm_client", lambda _cfg: fake)  # no real client/network
    monkeypatch.setattr("builtins.input", _scripted_input(inputs))   # don't block on stdin

    app.run()
    return fake


def _selected_department(caplog):
    """Extract the single 'Department selected: X' value logged by `app.run()`."""
    msgs = [
        r.getMessage()
        for r in caplog.records
        if r.name == "nl2sql.app" and r.getMessage().startswith("Department selected:")
    ]
    assert len(msgs) == 1, f"expected exactly one selection log, got {msgs}"
    return msgs[0].removeprefix("Department selected:").strip()


def test_startup_logs_a_valid_random_department(monkeypatch, temp_db, caplog):
    # No FORCED_DEPARTMENT → the real random branch runs.
    with caplog.at_level(logging.INFO):
        _run_startup(monkeypatch, temp_db)
    assert _selected_department(caplog) in {d.value for d in Department}


def test_startup_random_branch_logs_chosen_value(monkeypatch, temp_db, caplog):
    # Pin the random source so we can assert exact log text while still
    # exercising the random (non-forced) branch through app.run().
    monkeypatch.setattr(
        "nl2sql.entity.department.random.choice", lambda _seq: Department.MARKETING
    )
    with caplog.at_level(logging.INFO):
        _run_startup(monkeypatch, temp_db)
    assert _selected_department(caplog) == "Marketing"


def test_startup_forced_department_binds_guardrail(monkeypatch, temp_db, caplog, capsys):
    # Force a department, run one real query through the loop, and confirm the
    # startup selection actually pinned the views to that department.
    with caplog.at_level(logging.INFO):
        _run_startup(
            monkeypatch,
            temp_db,
            forced="Engineering",
            llm_responses=["SELECT Name, Department FROM v_employee"],
            inputs=("who is here?", "exit"),
        )
    assert _selected_department(caplog) == "Engineering"

    out = capsys.readouterr().out
    assert "Engineering" in out
    assert "Sales" not in out and "Marketing" not in out
