# NL2SQL Data Agent

A lightweight console application that translates natural-language questions into
SQL against a provided SQLite employee database, enforces a mandatory
**department guardrail**, and returns formatted results. It prioritizes
correctness, deterministic guardrail enforcement, and fail-safe behaviour over
feature breadth.

See the design documents for the full rationale as reference:
[High Level Design](./designs/high_level_design_nl2sql_agent.md) ·
[Low Level Design](./designs/low_level_design_nl2sql_agent.md).

---

## 1. Prerequisites

- **Python 3.11+** (developed and tested on 3.12).
- An **OpenAI API key** (only needed to run the live app; the tests do not need one).
- Dependencies in **requirements.txt**

## 2. Install Dependencies

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 3. Configure

All configuration is read from environment variables.
Provide your key either by exporting it:

```bash
export OPENAI_API_KEY=sk-...
```

or by copying the template and editing it (loaded automatically via `python-dotenv`):

```bash
cp .env.example .env
```

### Environment variables

Only these five settings are configurable:

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | — (required) | OpenAI credential |
| `LLM_PROVIDER` | `openai` | Selects the LLM implementation |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model id |
| `DB_PATH` | `employees.db` | SQLite file |
| `FORCED_DEPARTMENT` | unset → random | Pin the department (testing / demos) |

`FORCED_DEPARTMENT` overrides the random department selection — useful for demos
and integration tests. Leave it unset for the mandated random behaviour.


## 4. Run

```bash
python -m nl2sql
```

Example session:

```text
[INFO] user query: who are the software engineers? consider all the role contains software engineer., and list their role and department
[INFO] HTTP Request: POST https://api.openai.com/v1/chat/completions "HTTP/1.1 200 OK"
[INFO] attempt 1 generated SQL: SELECT Name, Role, Department
FROM v_employee
WHERE Role LIKE '%Software Engineer%'
[INFO] validated SQL: SELECT Name, Role, Department FROM v_employee WHERE Role LIKE '%Software Engineer%'
[INFO] status: success (19 rows)
SQL:
SELECT Name, Role, Department FROM v_employee WHERE Role LIKE '%Software Engineer%'

| Name               | Role                     | Department   |
|--------------------|--------------------------|--------------|
| Jack Nelson        | Senior Software Engineer | Engineering  |
| Helen Lee          | Software Engineer        | Engineering  |
| Gregory Mitchell   | Senior Software Engineer | Engineering  |
| Joshua Jackson     | Senior Software Engineer | Engineering  |
| Jeffrey Lewis      | Senior Software Engineer | Engineering  |
| Lisa Nelson        | Software Engineer        | Engineering  |
| Christopher Adams  | Software Engineer        | Engineering  |
| Jason Anderson     | Senior Software Engineer | Engineering  |
| Stephen Lewis      | Senior Software Engineer | Engineering  |
| Sandra Harris      | Senior Software Engineer | Engineering  |
| Cynthia Clark      | Software Engineer        | Engineering  |
| Stephanie Campbell | Senior Software Engineer | Engineering  |
| Helen Wright       | Software Engineer        | Engineering  |
| Samuel Ramirez     | Senior Software Engineer | Engineering  |
| Timothy Lee        | Senior Software Engineer | Engineering  |
| Dennis Johnson     | Senior Software Engineer | Engineering  |
| Jacob Nelson       | Software Engineer        | Engineering  |
| Charles Martin     | Software Engineer        | Engineering  |
| Timothy Sanchez    | Senior Software Engineer | Engineering  |

(19 rows)
```

The selected department is logged at startup and the generated SQL is shown with
every answer so you can iterate on ambiguous questions. Type `exit` or `quit`
(case-insensitive) to leave; `Ctrl-C` / `Ctrl-D` also exit cleanly.

## 5. Run tests

Tests need **no API key** — integration tests inject a `FakeLLM` and run against a
controlled fixture database (not the real `employees.db`).

```bash
pytest tests/unit -q          # unit tests
pytest tests/integration -q   # end-to-end tests
pytest                        # everything
```

## 6. Summary of Design

Natural-language input flows through a deterministic pipeline:

```
    input guard 
  → generate-valid-SQL (LLM + validate, with repair retries)
  → execute 
  → result guard 
  → format
```

- The LLM is treated as a SQL generator only, not a security boundary. 
- All enforcement is deterministic application logic plus database-level mechanisms.
- The guardrails are **defense-in-depth** in 5 layers, where each layer assumes the
previous may fail:

| Layer | Mechanism |
|---|---|
| 1 — Read-only connection | SQLite opened with `mode=ro`; writes fail at the driver |
| 2 — Prompt constraints (advisory) | LLM is shown only the three views, never base tables |
| 3 — SQL allowlist validation | `sqlglot` parse: one SELECT only, no DML/DDL/PRAGMA/ATTACH, views-only |
| 4 — View-level filtering | Temp views bake in `WHERE Department = <selected>` — the physical guarantee |
| 5 — Result validation | Every returned `Department` value re-checked against the session |

Package layout (a layered grouping of the LLD §1 modules):

```
nl2sql/
├── app.py                  # console entry: load config, wire pipeline, run loop
├── config.py               # all configuration (env vars + defaults)
├── entity/                 # domain types
│   ├── department.py        #   Department enum + selection
│   └── exceptions.py        #   typed exception hierarchy
├── service/                # components that "do" work
│   ├── agent.py             #   pipeline orchestrator + retry loop
│   ├── database.py          #   read-only connection + temp views + execution
│   └── guard.py             #   input / SQL / result guards
├── utils/                  # stateless helpers
│   ├── prompt.py            #   prompt construction
│   └── formatter.py         #   console rendering
└── llm/                    # provider-agnostic interface + OpenAI client + factory
```

The LLM provider is swappable: implement `LLMClient.complete()` in a new client
and add one branch to `llm/build_llm_client()`.


## 7. AI Tooling Usage

AI tooling was used across design, implementation, and review. Human judgment
and final decisions remained with the engineer.

The delivery cycle used three distinct agents in total:
1. A Design Agent
2. An Implementation Agent
3. A separate Code Review Agent using a different model

- **Design phase**
  - Agent: **Design Agent**
  - Tool: **Claude Code**
  - Model: **Opus 4.7**
  - How it helped: requirement analysis, HLD/LLD drafting support, acceptance
    criteria clarification, and assumption discovery between product asks and
    technical design.

- **Implementation phase**
  - Agent: **Implementation Agent**
  - Tool: **Claude Code**
  - Model: **Opus 4.7**
  - How it helped: generated initial code and tests from HLD/LLD, then assisted
    with iterative updates during human review.

- **Code review phase**
  - Agent: **Code Review Agent**
  - Tool: **GitHub Copilot (Chat in VS Code)**
  - Model: **GPT-5.3-Codex**
  - How it helped: requirement compliance checks, guardrail verification,
    contract/behavior checks, edge-case analysis, test-quality review, and
    documentation feedback.


## 8. Assumptions

- **Read-only scope.** The app opens the database with `mode=ro` and never mutates
  it. The take-home does not require this; it is a deliberate least-privilege
  decision (production HR writes belong in audited, human-in-the-loop workflows,
  not an ad-hoc NL CLI).
- **Department as a hard guardrail.** One department is pinned per session and
  enforced physically via temp views, so cross-department leakage is not possible
  through the supported query path.
- **Schema stability.** The schema (`Employee`, `Certification`, `Benefits`) is
  small and stable; the prompt schema is introspected from the live views so it
  stays in sync with reality.
- **Ambiguous questions** are answered with the LLM's best interpretation, with the
  generated SQL shown so the user can rephrase. Unanswerable questions yield a clear
  message via the `NO_SQL` escape hatch rather than a fabricated answer.
