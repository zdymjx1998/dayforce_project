# Low Level Design — NL2SQL Data Agent

This LLD refines the [HLD](./high_level_design_nl2sql_agent.md) into concrete modules, responsibilities, interfaces, configuration, and a test plan. It describes *what each module owns and exposes* without prescribing implementation code.

---

## 1. Module Map

```
dayforce_project/
├── employees.db                 # provided database (never modified)
├── README.md                    # setup / run / architecture / AI-tools / assumptions
├── requirements.txt             # pinned dependencies
├── .env.example                 # template for required env vars
├── nl2sql/
│   ├── __init__.py
│   ├── __main__.py              # enables `python -m nl2sql`; calls app.run()
│   ├── app.py                   # entry point: console loop + wiring
│   ├── config.py                # ALL configuration (req. 2)
│   ├── entity/                  # domain types (data, not behavior)
│   │   ├── __init__.py
│   │   ├── department.py        # Department enum + selection
│   │   └── exceptions.py        # typed exception hierarchy
│   ├── service/                 # components that perform work
│   │   ├── __init__.py
│   │   ├── agent.py             # orchestrator: pipeline + retry loop
│   │   ├── database.py          # read-only connection, temp views, execution
│   │   └── guard.py             # ALL guardrails: input / SQL / result (combined)
│   ├── utils/                   # stateless helpers
│   │   ├── __init__.py
│   │   ├── prompt.py            # prompt construction
│   │   └── formatter.py         # result rendering
│   └── llm/
│       ├── __init__.py          # build_llm_client() factory
│       ├── base.py              # LLMClient interface (req. 1)
│       └── openai_client.py     # OpenAI implementation (req. 1, v1)
└── tests/
    ├── __init__.py
    ├── conftest.py              # shared fixtures (test DB, fake LLM)
    ├── unit/
    │   ├── test_guard.py
    │   ├── test_department.py
    │   ├── test_database_views.py
    │   └── test_prompt.py
    └── integration/
        └── test_end_to_end.py
```

The package is organized into three layers: **`entity/`** holds passive domain types (the `Department` enum, the exception hierarchy), **`service/`** holds the stateful components that perform work (orchestrator, database, guardrails), and **`utils/`** holds the stateless pure-function helpers (prompt construction, formatting). `config.py` stays at the package root because it is startup/infrastructure wiring shared by every layer.

`service/guard.py` holds the three guardrail responsibilities (input legality, SQL validation, result validation) as separate classes in one module, since they share the single concern of enforcing safety.

---

## 2. Configuration — `config.py` (Requirement 2)

All configuration lives in one place (`config.py`). The code never hardcodes an API key. Configuration is split in two: a small set of **user-configurable** settings read from environment variables into a `Config` object (constructed once at startup and passed down), and a set of **fixed application constants** that are module-level constants — deliberately not exposed as env vars, because they encode design invariants (deterministic generation, the retry budget, guardrail limits) rather than preferences.

**User-configurable (environment variables):**

| Key | Env var | Default | Purpose |
|---|---|---|---|
| `OPENAI_API_KEY` | `OPENAI_API_KEY` | — (required) | OpenAI credential |
| `LLM_PROVIDER` | `LLM_PROVIDER` | `openai` | Selects the LLM implementation |
| `OPENAI_MODEL` | `OPENAI_MODEL` | `gpt-4o-mini` | Model id |
| `DB_PATH` | `DB_PATH` | `employees.db` | SQLite file |
| `FORCED_DEPARTMENT` | `FORCED_DEPARTMENT` | unset → random | Override selection for tests/demos |

**Fixed constants (not user-configurable):**

| Constant | Value | Purpose |
|---|---|---|
| `LLM_TEMPERATURE` | `0.0` | Deterministic generation |
| `LLM_TIMEOUT_SECONDS` | `30` | LLM call timeout |
| `QUERY_TIMEOUT_SECONDS` | `5` | Abort runaway queries |
| `MAX_INPUT_LENGTH` | `1000` | Input legality cap |
| `MAX_RETRIES` | `2` | Total attempts = 1 + MAX_RETRIES |
| `DEPARTMENTS` | `Sales, Marketing, Engineering` | Allowed departments |
| `VIEW_NAMES` | `v_employee, v_certification, v_benefits` | Validator allowlist |
| `INJECTION_MARKERS` | static list | Prompt-injection keyword block |

`Config.validate()` fails fast at startup: missing `OPENAI_API_KEY` (when provider is openai) or an invalid `FORCED_DEPARTMENT` raises `ConfigError`.

`FORCED_DEPARTMENT` is the hook integration tests use to "launch the app with a specific department" (req. 5) without monkeypatching `random`.

### `.env.example`

```bash
# Required
OPENAI_API_KEY=sk-your-key-here
# Optional (defaults shown)
LLM_PROVIDER=openai
OPENAI_MODEL=gpt-4o-mini
DB_PATH=employees.db
# Force a department instead of random (testing / demos); leave unset for random:
# FORCED_DEPARTMENT=Engineering
```

Env vars are exported by the evaluator before running (documented in README), e.g. `export OPENAI_API_KEY=...`, or via a local `.env` loaded by `python-dotenv`.

---

## 3. LLM Interface (Requirement 1)

A thin, provider-agnostic interface. Prompt construction and response cleaning live **outside** the client, so swapping providers means implementing one method.

- **`llm/base.py` — `LLMClient`**: abstract base class with a single method `complete(system_prompt, user_prompt) -> str` returning raw model text. The agent cleans and parses the text; the client stays dumb.
- **`llm/openai_client.py` — `OpenAIClient`**: implements `complete()` using the OpenAI v1 SDK chat-completions API, configured with model, temperature, and timeout. Wraps provider/network failures as `LLMError`.
- **`llm/__init__.py` — `build_llm_client(config)`**: factory mapping `config.LLM_PROVIDER` to an implementation. Unknown provider → `ConfigError`.

Adding (e.g.) Anthropic later = a new `anthropic_client.py` plus one branch in the factory. Tests substitute a `FakeLLM` that also implements `LLMClient` (see §13).

---

## 4. Department — `entity/department.py`

- **`Department`**: a string enum with `SALES`, `MARKETING`, `ENGINEERING` (values `"Sales"`, `"Marketing"`, `"Engineering"`).
- **`select_department(forced=None, rng=None)`**: returns the forced department if provided (raising `ValueError` for an invalid value), otherwise a random choice. The optional `rng` parameter lets unit tests seed selection deterministically.

---

## 5. Database Layer — `service/database.py`

Owns: read-only connection (Layer 1), temp views (Layer 4), execution, and schema introspection for the prompt. Exposes a `Database` class with:

- **`connect()`** — opens the SQLite connection with `file:<path>?mode=ro` (read-only), sets a row factory, creates the temp views, and installs the query timeout. Opening in read-only mode is Layer 1; performing it here also acts as a startup smoke test for the `mode=ro` + temp-view combination.
- **temp view creation** — builds three `CREATE TEMP VIEW` statements filtered to the selected department:
  - `v_employee` — `Employee` rows where `Department = <selected>`.
  - `v_certification` — `Certification` joined to `Employee`, filtered by department, **with the Employee `Department` exposed as a column**.
  - `v_benefits` — `Benefits` joined to `Employee`, filtered by department, **with `Department` exposed**.
- **`schema_description()`** — introspects the created views (via `PRAGMA table_info`) and returns a text block listing each view and its columns, for the prompt. Introspection keeps the prompt in sync with reality.
- **`execute(sql)`** — runs the validated SQL, returns `(columns, rows)`.
- **`close()`** — closes the connection (temp views vanish automatically).

Design notes:
- **`Department` column on cert/benefits views** lets the result guard (Layer 5) validate *every* view uniformly; base tables lack that column, so the view supplies it from the joined Employee row.
- **Inlining the department string is safe** — it comes from the `Department` enum, never from user input. No injection surface.
- **Temp views + `mode=ro`** work because temp objects live in SQLite's separate writable `temp` schema, leaving `employees.db` byte-for-byte unchanged.
- **Query timeout** — implemented via SQLite's progress handler with a per-query deadline (the handler returns non-zero past the deadline to abort the statement); calibration is an implementation detail.

---

## 6. Guardrails — `service/guard.py` (Combined)

All three guardrail responsibilities live here as separate classes sharing one module.

### `InputGuard` (HLD Step 3)
- **`check(text) -> str`** — trims input, then rejects (with `InputValidationError`) if it exceeds `MAX_INPUT_LENGTH`, contains disallowed control characters, or matches a prompt-injection marker. Returns the cleaned text. Empty input is handled by the loop (re-prompt), not treated as an error. Hygiene only, not semantic gating.

### `SQLValidator` (HLD Step 6 / Layer 3)
- Constructed with the view allowlist.
- **`validate(sql) -> str`** — parses with `sqlglot` (sqlite dialect) and rejects unless: exactly one statement; top-level is a `SELECT` (CTEs/UNION allowed); no write/DDL/PRAGMA/ATTACH nodes anywhere in the tree; every referenced table is in the allowlist (any `Employee`/`Certification`/`Benefits` or other base table → reject). Returns normalized SQL. Walks the whole tree, so subqueries, CTEs, and UNIONs are covered.
- **Column-level validation is intentionally not a security gate** — views + read-only already bound what is reachable, so a wrong column simply errors at execution and is retried. Left as optional best-effort to avoid false rejections.

### `ResultGuard` (HLD Layer 5)
- Constructed with the selected department.
- **`validate(columns, rows)`** — if a `Department` column is present, asserts every row matches the selected department, raising `GuardrailViolationError` otherwise. Aggregates without a `Department` column are skipped (covered by Layers 1–4).

---

## 7. Prompt Construction — `utils/prompt.py`

Pure functions, no state:
- **`build_system_prompt(schema_description)`** — embeds the views-only schema and the generation rules: emit exactly one read-only SELECT (CTEs allowed), reference only the views, never base tables, no DML/DDL/PRAGMA, and emit the literal `NO_SQL` when the question is unanswerable. Output is SQL or `NO_SQL` only — no prose, no markdown.
- **`build_user_prompt(question)`** — wraps the user question.
- **`build_repair_prompt(question, bad_sql, error)`** — used on retries; includes the rejected SQL and the validation reason and asks for a corrected single SELECT or `NO_SQL`.

Schema text comes from `Database.schema_description()` and never mentions base tables, structurally steering the LLM toward views.

---

## 8. Formatter — `utils/formatter.py`

- **`format_output(columns, rows, sql)`** — renders a readable console block: the generated SQL (always shown, per HLD §10, so users can iterate on ambiguous questions), a `tabulate` table of rows, and a row count; an empty result set produces a clear "no matching results" message rather than blank output.

---

## 9. Agent Orchestrator — `service/agent.py`

Wires the pipeline and owns the retry loop. Exposes:
- **`answer(question) -> str`** — runs the full pipeline: input guard → generate-valid-SQL (with retries) → execute → result guard → format. Raises typed exceptions that the console loop maps to messages.
- **generate-valid-SQL (private)** — calls the LLM, strips any markdown fences, returns early raising `UnanswerableQuestionError` on `NO_SQL`, validates, and on `SQLValidationError` builds a repair prompt and retries up to `MAX_RETRIES` (3 attempts total). After the final failed attempt, raises `SQLValidationError`.

---

## 10. Console Entry — `app.py` (Entry Point)

- **`run()`** — loads `.env` (optional), constructs and validates `Config`, configures logging, selects the department and logs it (`[INFO] Department selected: ...`), opens the `Database`, builds the LLM client and the `Agent`, then enters the interactive loop:
  - reads a line; `exit`/`quit` (case-insensitive) ends the loop; blank input re-prompts;
  - otherwise calls `agent.answer()` and prints the result, catching `NL2SQLError` subclasses and printing the mapped user message;
  - `EOF`/`Ctrl-C` exits cleanly; the database connection is closed in a `finally` block.

`__main__.py` simply calls `app.run()` so `python -m nl2sql` works.

---

## 11. Exceptions — `entity/exceptions.py`

A typed hierarchy rooted at `NL2SQLError`, mirroring the HLD §11 failure table. The console loop maps each to a distinct user message.

| Exception | User message (HLD §11) | Retry? |
|---|---|---|
| `ConfigError` | startup failure, app exits | n/a |
| `InputValidationError` | "Your question is too long / contains disallowed content" | no |
| `UnanswerableQuestionError` | "I can't answer that with the available data" | no |
| `SQLValidationError` | "I couldn't generate a valid query — please rephrase" | yes (≤2) |
| `QueryExecutionError` | "Query execution failed" | no |
| `GuardrailViolationError` | "Internal safety check failed — query aborted" | no (logged ERROR) |
| `LLMError` | "The language model is unavailable right now" | no |

---

## 12. Logging / Audit (HLD §12)

`app.py` configures stdlib `logging`. The agent logs at INFO: department, user query, generated SQL per attempt, validation failures (with reason), final status. `GuardrailViolationError` logs at ERROR as a high-signal breach indicator.

---

## 13. Dependencies — `requirements.txt` (Requirement 4)

Versions are pinned. Exact patch versions are locked via `pip freeze` at implementation time; the planned pins are:

```
openai==1.59.6
sqlglot==26.0.0
python-dotenv==1.0.1
tabulate==0.9.0
pytest==8.3.4
```

- `openai` — v1 SDK (the `OpenAI()` client surface).
- `sqlglot` — deterministic SQL parsing/validation.
- `python-dotenv` — optional `.env` loading for local dev.
- `tabulate` — readable console tables.
- `pytest` — unit + integration tests (test-only dependency).

---

## 14. README outline (Requirement 3)

`README.md` will contain, in order:

1. **Prerequisites** — Python 3.11+, an OpenAI API key.
2. **Install** — create a venv, `pip install -r requirements.txt`.
3. **Configure** — `export OPENAI_API_KEY=sk-...` (or copy `.env.example` → `.env`); a table of the configurable env vars and defaults, plus a note that the remaining settings are fixed constants.
4. **Run** — `python -m nl2sql`, plus an example session showing the `[INFO] Department selected: ...` line and a sample query/answer.
5. **Run tests** — `pytest tests/unit`, `pytest tests/integration` (both run without an API key), and `pytest` for all.
6. **Architecture** — short summary + the layered guardrail model, linking to HLD/LLD.
7. **AI tools used** — which assistants and how (acceptance criterion #7).
8. **Assumptions** — read-only scope and its rationale (HLD §3.6), department-as-guardrail, schema stability.

---

## 15. Test Plan (Requirement 5)

Tests need **no API key**: integration tests inject a `FakeLLM`. A controlled fixture DB (not the real `employees.db`) gives deterministic assertions across all three departments.

### Shared fixtures — `tests/conftest.py`
- **`temp_db`** — builds a SQLite file with known Employee/Certification/Benefits rows across Sales, Marketing, and Engineering, returning its path.
- **`FakeLLM`** — an `LLMClient` returning scripted responses in order and recording the prompts it received (so retry/repair behavior can be asserted).

### Unit tests

| File | Cases |
|---|---|
| `test_guard.py` | **InputGuard**: empty→cleaned; over-limit→error; control chars→error; injection marker→error; normal→passes. **SQLValidator**: valid view SELECT→ok; base-table reference→error; `INSERT`/`UPDATE`/`DELETE`/`DROP`→error; two statements→error; `PRAGMA`/`ATTACH`→error; CTE on views→ok; subquery referencing base table→error. **ResultGuard**: foreign-dept row→`GuardrailViolationError`; matching rows→ok; no `Department` column→skipped |
| `test_department.py` | forced returns that dept; invalid forced→`ValueError`; seeded `rng` deterministic; result always within enum |
| `test_database_views.py` | each view returns ONLY selected-dept rows; cert/benefits views expose `Department`; write attempt raises (read-only); temp views absent from `employees.db` after close |
| `test_prompt.py` | system prompt contains all view names + `NO_SQL` instruction; does NOT contain base-table names |

### Integration tests — `tests/integration/test_end_to_end.py`

Each test forces a department and wires the real `Agent` with a `FakeLLM`, asserting either the correct result or the correct raised exception.

| Scenario | FakeLLM emits | Assertion |
|---|---|---|
| Happy path | `SELECT Name FROM v_employee` | rows returned; every row in forced department |
| Cross-dept leak attempt | `SELECT * FROM Employee` | `SQLValidationError` after retries; never executes |
| Aggregate | `SELECT COUNT(*) FROM v_employee` | count equals fixture count for that dept only |
| Unanswerable | `NO_SQL` | `UnanswerableQuestionError`; no DB call |
| Write attempt | `DELETE FROM v_employee` | `SQLValidationError`; fixture row count unchanged |
| Self-repair | base-table SQL, then valid view SQL | succeeds on retry; recorded prompts show repair was used |
| Physical guarantee | force dept A (fixture has A+B+C), `SELECT * FROM v_employee` | returned departments == {A}; proves Layer 4 |

### Startup integration tests — `tests/integration/test_startup.py`

Drive the real `app.run()` entrypoint (acceptance criterion #1) hermetically — the OpenAI client factory is replaced with a `FakeLLM`, `.env` loading and the blocking input loop are patched out, and the fixture DB is used via `DB_PATH`. This covers the startup *wiring* (select → log → bind guardrail), complementing the selection-logic unit tests in `test_department.py`.

| Scenario | Setup | Assertion |
|---|---|---|
| Random selection logged | no `FORCED_DEPARTMENT` | exactly one `Department selected: X` INFO log; `X` ∈ the three departments |
| Random branch deterministic | patch `random.choice` → `Marketing` | log reads `Department selected: Marketing` (random, non-forced branch) |
| Forced selection binds guardrail | `FORCED_DEPARTMENT=Engineering`, run one query | log reads `Engineering`; printed rows are all Engineering, none from other departments |

Run: `pytest` (all), `pytest tests/unit -q`, `pytest tests/integration -q`.

---

## 16. HLD → LLD Traceability

| HLD element | LLD location |
|---|---|
| Layer 1 read-only conn | `service.database.Database.connect` (`mode=ro`) |
| Layer 2 prompt | `utils.prompt.build_system_prompt` (views-only schema) |
| Layer 3 SQL allowlist | `service.guard.SQLValidator` |
| Layer 4 view filtering | `service.database` temp views |
| Layer 5 result check | `service.guard.ResultGuard` |
| Step 3 input legality | `service.guard.InputGuard` |
| Retry strategy (§8) | `service.agent` generate-valid-SQL loop |
| Failure handling (§11) | `entity.exceptions` + `app` message mapping |
| Audit logging (§12) | `service.agent` + `app` logging |
| Read-only scope (§3.6) | `Config.DB_PATH` + `mode=ro`; README assumptions |
| LLM provider (req. 1) | `llm.base.LLMClient` + `llm.openai_client` + factory |

---

## 17. Implementation Decisions (Resolved)

These decisions were finalized during implementation and are reflected in the codebase:

1. **Python version** — 3.11+ (developed and tested on 3.12).
2. **Default model** — `gpt-4o-mini`, overridable via `OPENAI_MODEL`.
3. **Column-level validation** — not implemented as a security gate; security relies on views + read-only + the table allowlist, so a wrong column simply errors at execution and is retried.
4. **Query timeout** — implemented via SQLite's progress handler with a per-query deadline; the watchdog `interrupt()` alternative was not used.
5. **Configuration surface** — only `OPENAI_API_KEY`, `LLM_PROVIDER`, `OPENAI_MODEL`, `DB_PATH`, and `FORCED_DEPARTMENT` are environment-configurable. All other settings (`LLM_TEMPERATURE`, `LLM_TIMEOUT_SECONDS`, `QUERY_TIMEOUT_SECONDS`, `MAX_INPUT_LENGTH`, `MAX_RETRIES`, plus the view allowlist and injection markers) are fixed module-level constants in `config.py`, because they encode design invariants rather than preferences (see §2).
6. **Package layout** — modules are grouped into `entity/` (domain types), `service/` (orchestrator, database, guardrails), and `utils/` (prompt, formatter), with `config.py` and `app.py` at the package root (see §1).
