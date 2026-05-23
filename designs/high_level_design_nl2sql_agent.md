# High Level Design — NL2SQL Data Agent

## 1. Overview

This document describes the High Level Design (HLD) for a lightweight Natural Language to SQL (NL2SQL) console application built for the Data Agents take-home assignment.

The system enables users to ask natural language questions against a provided SQLite employee database. The application translates the request into SQL, validates the generated query against strict security guardrails, executes the query, and returns formatted results.

The primary design goals are:

- Correctness
- Deterministic guardrail enforcement
- Simplicity
- Explainability
- Failure safety


---

# 2. Scope

The application supports:

- Natural language querying
- SQL generation using an LLM
- SQLite query execution (read-only)
- Department-level access guardrails enforced through database views
- Input legality checks
- SQL allowlist validation
- Structured retry handling
- Graceful failure handling
- Interactive console workflow

The application does NOT include:

- Web UI
- Authentication
- Distributed systems
- Async execution
- Multi-agent orchestration
- Vector databases / RAG infrastructure
- Persistent conversation memory
- Semantic intent classification of user queries
- Write operations against the employee database (see §3.6)

---

# 3. Assumptions

## 3.1 Database Assumptions

The provided SQLite database contains:

- Employee
- Certification
- Benefits

Relationships are assumed to be valid and consistent.

The schema is considered relatively small and stable.

The application opens the database in read-only mode (`mode=ro`). Base table contents are never modified by the application. The reasoning for restricting scope to read operations is documented in §3.6.

---

## 3.2 User Assumptions

Users are expected to ask questions related to:

- Employees
- Certifications
- Benefits

Users may ask:

- Clear questions
- Ambiguous questions
- Invalid questions
- Out-of-scope questions

The system should fail safely rather than hallucinate answers. Ambiguous questions are answered with the LLM's best interpretation, and the generated SQL is shown to the user so they can rephrase if needed.

---

## 3.3 LLM Assumptions

The LLM is treated as:

- A semantic reasoning engine
- A SQL generation engine

All security enforcement must occur outside the LLM.

---

## 3.4 Guardrail Assumptions

A department guardrail is mandatory.

At application startup:

- One department is randomly selected:
  - Sales
  - Marketing
  - Engineering

The selected department is enforced through **temporary database views** that are pre-filtered to that department. The LLM is only shown the view schema and has no knowledge of the underlying base tables. Combined with a read-only connection and a SQL allowlist validator, this makes cross-department data leakage physically impossible through the supported query path.

Cross-department data leakage must never occur.

---

## 3.5 Operational Assumptions

The application is:

- Single-user
- Console-based
- Synchronous
- Lightweight

No high concurrency requirements exist.

SQLite performance is assumed to be sufficient.

---

## 3.6 Read-Only Scope Assumption

The take-home specification does not explicitly require read-only behavior. Restricting the application to read operations is a deliberate scope decision documented here so the assumption is explicit and defensible.

The reasoning:

- **Least privilege.** In production, write access to operational HR data (salaries, employment dates, benefits balances) is typically restricted to a small set of authorized users — and even within that set, individual administrators rarely have unilateral mutation rights.
- **Structured write paths.** Production mutations are normally performed through versioned migrations, audited APIs, or ticketed change-management workflows — not through ad-hoc natural-language commands issued at a CLI.
- **Human in the loop.** Mutating operations against personnel records should not be fully automated by an LLM. A human must retain the final commit decision for any change with real-world consequences (compensation, benefits, employment status).

For these reasons, an LLM-driven natural-language CLI is the wrong shape for production writes. Enabling writes is treated as a Future Improvement (§15) requiring a separate design pass — covering authorization, approval workflow, dry-run / diff preview, audit, and explicit human confirmation — not merely relaxing the connection mode.

---

# 4. Architectural Principles

## 4.1 Deterministic Security

Prompt engineering is treated as advisory only.

All critical security constraints must be enforced through deterministic application logic and database-level mechanisms (views, read-only connections).

---

## 4.2 Separation of Responsibilities

The system separates:

| Responsibility | Owner |
|---|---|
| Semantic interpretation | LLM |
| Input hygiene | Application |
| Security enforcement | Application + SQLite (views, read-only) |
| SQL validation | Application |
| Data access policy | Database views |
| Result validation | Application |

---

## 4.3 Fail Safe Behavior

If the system cannot safely generate or validate a query:

- The query must not execute
- The system must return a controlled failure response with a specific, actionable reason

The system should never hallucinate database results.

---

## 4.4 Simplicity First

The system intentionally avoids unnecessary complexity, including:

- Async orchestration
- Multi-agent systems
- Vector databases
- Distributed components
- Pre-LLM semantic intent classifiers (the LLM is asked to emit `NO_SQL` for unanswerable questions instead)

The architecture is optimized for clarity and reliability.

---

## 4.5 Defense in Depth

Every guardrail layer is designed under the assumption that all prior layers may fail. No single layer is solely relied upon for security.

---

# 5. Technology Stack

| Component | Technology |
|---|---|
| Language | Python |
| LLM Orchestration | LangChain or direct provider SDK (finalized in LLD) |
| Database | SQLite (opened in read-only mode) |
| LLM Provider | Configurable |
| SQL Parsing / Validation | sqlglot |
| Logging | Python logging |

---

# 6. High Level Workflow

## Step 1 — Application Startup

At startup:

1. Load configuration
2. Open SQLite connection in read-only mode (`file:employees.db?mode=ro`)
3. Randomly select a department from `{Sales, Marketing, Engineering}`
4. Create temporary views on the connection, pre-filtered to the selected department:
   - `v_employee` — rows from `Employee` where `Department = <selected>`
   - `v_certification` — rows from `Certification` joined to `Employee` and filtered by department
   - `v_benefits` — rows from `Benefits` joined to `Employee` and filtered by department
5. Persist the selected department and the view allowlist `{v_employee, v_certification, v_benefits}` in application state
6. Log the selected department

Example:

```text
[INFO] Department selected: Engineering
```

Temporary views exist only for the lifetime of the connection and never modify the `employees.db` file on disk.

---

## Step 2 — User Input

The application enters an interactive console loop.

The user submits a natural language query.

The loop continues until the user enters `exit` or `quit` (case-insensitive).

Example:

```text
Who has AWS certifications?
```

---

## Step 3 — Input Legality Check

Before any LLM call, the application validates that the user input is well-formed and non-pathological:

| Check | Action on failure |
|---|---|
| Non-empty after trim | Re-prompt the user |
| Length within configured cap (e.g. 1000 characters) | Reject with a clear message |
| No disallowed control characters or unicode classes | Reject with a clear message |
| No obvious prompt-injection markers (`ignore previous`, role tokens like `Human:`, `Assistant:`, `[INST]`, etc.) | Reject with a clear message |

This step is **input hygiene**, not semantic gating. It does not attempt to classify whether the question is "answerable" — the SQL generator handles that via a `NO_SQL` escape hatch. Because the view layer already makes the blast radius of prompt injection low, this check exists primarily to reduce noise and cost, not as a primary security boundary.

---

## Step 4 — Prompt Construction

The application constructs a prompt containing:

- The schema of the three views only (no reference to base tables)
- View shapes (column names and types after joining/filtering)
- SQL generation rules:
  - Emit a single read-only SQL statement, SQLite-compatible
  - Reference only `v_employee`, `v_certification`, `v_benefits`
  - If the question cannot be answered with the available views, emit the literal string `NO_SQL` and nothing else
- The user query

The LLM is invoked with `temperature = 0` for deterministic generation.

---

## Step 5 — SQL Generation

The LLM produces either:

- A single SQL statement (a `SELECT`, optionally with CTEs), or
- The literal `NO_SQL` signal

If the response is `NO_SQL`, the application returns a clear "I cannot answer that with the available data" message and continues the loop without invoking the validator or the retry loop.

---

## Step 6 — SQL Validation

The generated SQL is parsed using `sqlglot`.

Validation checks include:

- Parses as a single statement (no `;`-separated multiple statements)
- Top-level statement is `SELECT` (CTEs via `WITH` allowed)
- Read-only: no `INSERT/UPDATE/DELETE/DROP/ATTACH/PRAGMA/...`
- All referenced tables belong to the view allowlist `{v_employee, v_certification, v_benefits}`; any reference to base tables (`Employee`, `Certification`, `Benefits`) is rejected
- All referenced columns belong to those views

Validation is deterministic. Regex-based validation is intentionally avoided.

---

# 7. Guardrail Enforcement Strategy

The system uses a layered guardrail model. Each layer assumes all prior layers may fail.

---

## Layer 1 — Read-Only Connection

The SQLite connection is opened with `mode=ro`. Any write attempt fails at the driver level regardless of what SQL reaches the database. This layer is the implementation of the read-only scope decision in §3.6.

---

## Layer 2 — Prompt Constraints (Advisory)

The schema given to the LLM contains only the three views. The prompt instructs the LLM to reference views only.

This layer is advisory.

---

## Layer 3 — SQL Allowlist Validation

The application validates that:

- The query references only allowlisted view names
- No base table is referenced
- Only `SELECT` (with optional CTEs) is used
- A single statement is produced

Unsafe SQL is rejected.

---

## Layer 4 — View-Level Filtering

The temporary views themselves contain a baked-in `WHERE Department = <selected>` clause. Even if Layers 2 and 3 are bypassed, any successful query against a view returns only rows from the selected department.

This is the physical guarantee.

---

## Layer 5 — Result Validation

After execution:

- If the result set includes a `Department` column, every returned row is checked against the selected department
- Any row violating the guardrail triggers immediate rejection and a logged incident

This serves as a final defense layer and a sanity check that the view definitions match the selected department.

---

# 8. Retry Strategy

Retries are only allowed for recoverable failures.

Examples of recoverable failures:

- Invalid SQL syntax
- Reference to base tables instead of views
- Invalid column references
- Multiple statements emitted

Retry process:

1. Validation failure occurs
2. A structured failure reason is appended to a repair prompt
3. LLM attempts SQL repair
4. Validation re-runs

Total attempts:

```text
3 (1 initial + 2 retries)
```

If validation still fails after the final attempt:

- Query execution is aborted
- The user receives a controlled failure response

Retries are NOT performed for `NO_SQL`, input legality failures, or non-recoverable errors such as database connection loss.

---

# 9. Query Execution

Validated SQL executes against the read-only SQLite connection.

Execution rules:

- The connection is read-only (`mode=ro`)
- Single statement only
- No schema modification (physically prevented by `mode=ro`)
- A query timeout is applied to prevent runaway queries

The system retrieves raw rows directly from SQLite.

---

# 10. Result Formatting

The application formats rows into a human-readable console response. The LLM is NOT responsible for synthesizing final answers from raw data — the database remains the source of truth.

For transparency and to support user iteration on ambiguous queries, the application also displays the **generated SQL** alongside the result.

Empty result sets are reported with a clear "no matching results" message rather than blank output.

---

# 11. Failure Handling

The system handles failures gracefully with **distinct, actionable messages** at each failure point.

| Failure Type | Behavior | Example message |
|---|---|---|
| Empty / whitespace input | Re-prompt | (silent re-prompt) |
| Input too long or malformed | Reject before LLM call | "Your question exceeds the maximum length" |
| LLM returns `NO_SQL` | Reject without retry | "I can't answer that with the available data" |
| SQL validation failure | Retry up to 2× then reject | "I couldn't generate a valid query — please rephrase" |
| Empty results | Inform user | "No matching results in <Department>" |
| Database error | Controlled error message | "Query execution failed" |
| Result guardrail violation | Hard reject and log incident | "Internal safety check failed — query aborted" |

The system must never fabricate results.

---

# 12. Audit Logging

The system records:

- User query
- Generated SQL (and each retry attempt's SQL)
- Validation failures with structured reason codes
- Retry attempts
- Final execution status
- Layer 5 result-validation rejections (high signal — indicates a guardrail breach)

Logs may contain sensitive data (names, salaries). Logging destination, redaction, and retention are deployment concerns and are not addressed by this HLD.

---

# 13. Security Considerations

Security is enforced outside the LLM, primarily at the database boundary.

The system protects against:

- Cross-department leakage (views + allowlist validation + result check)
- Write operations (read-only connection — see §3.6)
- Invalid table access (view allowlist)
- Dangerous SQL operations (SELECT-only validation)
- Pathological input (input legality check)
- Prompt-injection consequences (low blast radius due to view layer)

The system assumes prompt engineering alone is insufficient for security.

---

# 14. Non-Goals

The following are intentionally excluded:

- Full conversational memory
- Autonomous multi-agent reasoning
- Fine-tuned models
- RAG pipelines
- Embedding search
- Streaming responses
- High availability infrastructure
- Horizontal scaling
- Semantic intent classification as a pre-LLM gate
- Write operations against the employee database (rationale in §3.6)

---

# 15. Future Improvements

Potential future enhancements include:

- Role-based access control beyond department
- Follow-up clarification prompts for ambiguous queries
- Streaming responses
- Multi-database support
- Semantic caching
- Observability dashboards
- Production-grade retry orchestration
- Persistent audit log with PII redaction
- **Structured write workflow** — would require a dedicated design pass covering: scoped authorization, dry-run / diff preview of proposed mutations, explicit human confirmation as the final commit trigger, comprehensive audit trail, and database-side enforcement via `INSTEAD OF` triggers on department-filtered views. Enabling writes is not a matter of relaxing the connection mode; see §3.6 for the underlying rationale.
