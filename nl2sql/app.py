"""Console entry point (LLD §10): load config, wire the pipeline, run the loop."""

from __future__ import annotations

import logging

from nl2sql.service.agent import Agent
from nl2sql.config import (
    INJECTION_MARKERS,
    MAX_INPUT_LENGTH,
    MAX_RETRIES,
    QUERY_TIMEOUT_SECONDS,
    VIEW_NAMES,
    Config,
)
from nl2sql.service.database import Database
from nl2sql.entity.department import select_department
from nl2sql.entity.exceptions import (
    ConfigError,
    GuardrailViolationError,
    InputValidationError,
    LLMError,
    NL2SQLError,
    QueryExecutionError,
    SQLValidationError,
    UnanswerableQuestionError,
)
from nl2sql.service.guard import InputGuard, ResultGuard, SQLValidator
from nl2sql.llm import build_llm_client
from nl2sql.utils.prompt import build_system_prompt

logger = logging.getLogger("nl2sql.app")

# Fixed messages when cannot handle user's query, 
# InputValidationError uses its own specific message.
_MESSAGES: dict[type, str] = {
    UnanswerableQuestionError: "I can't answer that with the available data.",
    SQLValidationError: "I couldn't generate a valid query — please rephrase.",
    QueryExecutionError: "Query execution failed.",
    GuardrailViolationError: "Internal safety check failed — query aborted.",
    LLMError: "The language model is unavailable right now.",
}


def _user_message(exc: NL2SQLError) -> str:
    if isinstance(exc, InputValidationError):
        return str(exc)  # already specific (length vs. content)
    return _MESSAGES.get(type(exc), "Something went wrong.")


def _load_dotenv() -> None:
    """Optionally load a local .env for development (no-op if dotenv is absent)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def run() -> None:
    _load_dotenv()
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")

    config = Config.from_env()
    try:
        config.validate()
        llm = build_llm_client(config)
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return

    department = select_department(config.FORCED_DEPARTMENT)
    logger.info("Department selected: %s", department)

    database = Database(config.DB_PATH, department, QUERY_TIMEOUT_SECONDS)
    database.connect()
    try:
        agent = Agent(
            llm=llm,
            database=database,
            department=department,
            input_guard=InputGuard(MAX_INPUT_LENGTH, INJECTION_MARKERS),
            sql_validator=SQLValidator(VIEW_NAMES),
            result_guard=ResultGuard(department),
            system_prompt=build_system_prompt(database.schema_description()),
            max_retries=MAX_RETRIES,
        )
        _loop(agent)
    finally:
        database.close()


def _loop(agent: Agent) -> None:
    print("NL2SQL agent ready. Ask a question, or type 'exit' / 'quit' to leave.")
    while True:
        try:
            line = input("\n> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if line.strip().lower() in ("exit", "quit"):
            break
        if not line.strip():
            continue

        try:
            print(agent.answer(line))
        except NL2SQLError as exc:
            print(_user_message(exc))
