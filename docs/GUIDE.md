# AgentHive — Supervisor-Led Multi-Agent Intelligence Platform

AgentHive turns one complex business request into a coordinated piece of work done by five specialist agents.
A **Supervisor** plans the work and routes it through a **LangGraph** state graph. A **Researcher** (Tavily web
search) and a **Data Analyst** (Pandas) run in parallel. A **Writer** drafts the report and a **Reviewer** checks
it. A **human** then approves it, asks for changes or rejects it. Every step is checkpointed to SQLite, so a paused
or crashed workflow resumes where it stopped.

> Example: *"Research the latest developments in the AI industry, analyze the uploaded dataset, identify important
> trends, compare the findings and prepare a professional business report."*

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["Streamlit frontend :8501"]
        D[Dashboard / New Task] --- A[Agent Activity] --- R[Report Preview] --- H[Approval & Review]
    end
    subgraph API["FastAPI backend :8000"]
        RT[REST routes] --> WS[WorkflowService<br/>background runs, resume]
    end
    subgraph G["LangGraph StateGraph (shared AgentHiveState)"]
        S((Supervisor))
        S -- "research" --> RE[Researcher]
        S -- "analyze" --> AN[Data Analyst]
        S -- "research_and_analyze<br/>(parallel fan-out)" --> RE & AN
        S -- "write" --> WR[Writer]
        S -- "review" --> RV[Reviewer]
        S -- "human_approval" --> HA{{Human approval<br/>interrupt}}
        RE --> S
        AN --> S
        WR --> S
        RV --> S
        HA --> S
        S -- finalize --> F([Final report])
        S -- reject --> X([Rejected])
        S -- fail --> E([Failed])
    end
    UI -- HTTP/JSON --> API
    WS --> G
    RE -. tool .-> T[(Tavily)]
    AN -. tool .-> P[(Pandas + Matplotlib)]
    S & RE & AN & WR & RV -. LLM .-> L[(Groq)]
    G -. checkpoints .-> C[(SQLite<br/>checkpoints.sqlite)]
    WS -. events/history .-> DB[(SQLite<br/>agenthive.sqlite)]
    G -. traces .-> LF[(Langfuse — optional)]
```

**Hub-and-spoke design.** The Supervisor is the only node with conditional edges. Every specialist returns to the
Supervisor. It reads shared state and decides the next step by writing `next_action`, which
`graph/routing.py` maps to node names. When it returns `["researcher", "analyst"]`, both run in the same super-step
(fan-out). The Supervisor runs again once both have finished (fan-in).

### Workflows the Supervisor can choose

| Request type | Path |
|---|---|
| Research only | Supervisor → Researcher → Supervisor → Writer → Supervisor → Reviewer → Supervisor → Human Approval → Final |
| Data only | Supervisor → Analyst → … → Human Approval → Final |
| Combined | Supervisor → **Researcher ∥ Analyst** → Supervisor → Writer → … → Human Approval → Final |
| Reviewer: revision | … Reviewer → Supervisor → Writer / Researcher / Analyst (issue's `target_agent`) → … → Reviewer |
| Human: changes | Human Approval → Supervisor (LLM routes the feedback) → Writer / Researcher / Analyst → Reviewer → Human Approval |

---

## Agents

| Agent | Responsibility | LLM role | Deterministic guarantees |
|---|---|---|---|
| **Supervisor** (`agents/supervisor.py`) | Plans the work (`ExecutionPlan`), chooses the specialists, routes after every step, handles reviewer and human feedback, enforces limits and timeouts | Planning, and routing human feedback (`FeedbackRouting`) | Disables analysis if there is no valid dataset; caps the number of queries; review and revision limits; deadline; max iterations |
| **Researcher** (`agents/researcher.py`) | Runs Tavily queries, deduplicates sources (S1, S2…), extracts findings | Extracts `ResearchSynthesis` findings that cite source IDs | Findings that cite a non-existent source are **dropped**; search failures become `failed` / `partial` status, never invented content |
| **Data Analyst** (`agents/analyst.py`) | Loads CSV/Excel, profiles it, runs the analyses, draws charts | Chooses *which* analyses to run (`AnalysisPlan`) | **Pandas computes every number**. Column names chosen by the LLM are checked against the real data; invalid ones are skipped with a warning |
| **Writer** (`agents/writer.py`) | Writes the Markdown report with separate research and data sections and `[S#]` citations | Writes the report | Given pre-formatted dataset facts to copy word for word |
| **Reviewer** (`agents/reviewer.py`) | Quality gate: `APPROVED` or `REVISION_REQUIRED` | Judges quality, contradictions and relevance (`ReviewVerdict`) | `tools/report_checks.py` checks citations against real sources, **every number in the Data section against Pandas output**, and the required sections. High-severity automated issues override an LLM approval |

### Shared state (`backend/app/state.py`)

`AgentHiveState` is a `TypedDict` that all nodes read and write: `conversation_id`, `user_request`, `execution_plan`,
`uploaded_file_metadata`, `research_tasks`, `research_results`, `analysis_results`, `writer_draft`, `draft_version`,
`reviewer_feedback`, `review_attempts`, `human_feedback`, `human_revision_count`, `approval_status`, `final_report`,
`current_agent`, `execution_status`, `iteration_count`, `errors`, `execution_metadata`, `next_action`,
`revision_target`, `revision_instructions`.

Fields that the parallel branches can both write use **reducers**:
- `errors`, `reviewer_feedback` and `human_feedback` are appended (`operator.add`).
- `execution_metadata` is merged.
- `current_agent` and `execution_status` take the latest value.

This lets the Researcher and Analyst update state in the same super-step without conflicts.

### Checkpointing and resume

- `SqliteSaver` (`data/checkpoints.sqlite`) persists state after every super-step, keyed by `thread_id = workflow_id`.
- **Human approval** uses `langgraph.types.interrupt()`. The run stops and the checkpoint is saved. The API later
  resumes it with `Command(resume={"decision": ..., "feedback": ...})`. Restarting the API in between is safe.
  The test suite rebuilds the whole service on the same database files to prove this.
- **Crash recovery:** at startup, workflows still marked `running` are set to `interrupted`.
  `POST /workflows/{id}/resume` continues from the last checkpoint. Completed agents (for example Research) are
  **not** re-run.
- Waiting for a human does not count towards `WORKFLOW_TIMEOUT_SECONDS`, because the deadline is reset on each run.

### Human-in-the-loop

1. The Reviewer approves the draft, or the review limit is reached. The workflow pauses (`awaiting_approval`).
2. In **Approval and Review** you can:
   - **Approve:** the report is finalized and can be downloaded as Markdown or PDF.
   - **Request changes:** your feedback is stored in `human_feedback`. The Supervisor's LLM routes it to the
     Writer, Researcher or Analyst. The draft is regenerated, reviewed again and comes back to you. Earlier
     research and analysis are kept.
   - **Reject:** the workflow ends as `rejected`.
3. You get at most `MAX_HUMAN_REVISIONS` rounds of changes; after that you must approve or reject.

### Safety limits

| Limit | Default | Where |
|---|---|---|
| Reviewer attempts per round | 3 | `MAX_REVIEW_ATTEMPTS`; then escalates to the human with the open issues |
| Human revision rounds | 3 | `MAX_HUMAN_REVISIONS` |
| Graph super-steps | 60 | `GRAPH_RECURSION_LIMIT` (`GraphRecursionError` → `failed`) |
| Supervisor iterations | 30 | `MAX_SUPERVISOR_ITERATIONS` |
| Workflow wall-clock | 900 s | `WORKFLOW_TIMEOUT_SECONDS` |
| LLM / search retries | 2 (backoff) | `LLM_MAX_RETRIES`, `SEARCH_MAX_RETRIES` |
| Upload size / rows | 10 MB / 200k | `MAX_UPLOAD_MB`, `max_dataset_rows` |

---

## Technology stack (pinned in `requirements.txt`)

Python 3.11–3.13 · LangGraph 1.2.25 (+ `langgraph-checkpoint-sqlite` 3.1.3) · LangChain Core 1.9.2 ·
`langchain-groq` 1.2.1 · Tavily (`tavily-python` 0.8.5) · Pandas 3.1.2 · FastAPI 0.165.2 · Uvicorn 0.55 ·
Streamlit 1.68 (+ Altair 6.3) · Langfuse 5.3.0 · Pydantic 2.14 · SQLite · Matplotlib 3.11 · fpdf2 2.9 · pytest 9.2

## Project structure

```
Agent_Hive/
├── backend/app/
│   ├── agents/          supervisor, researcher, analyst, writer, reviewer, human_approval, base
│   ├── graph/           builder.py (StateGraph), routing.py (conditional edges)
│   ├── state.py         shared AgentHiveState + reducers
│   ├── tools/           web_search.py (Tavily+mock), data_analysis.py (Pandas), report_checks.py
│   ├── prompts/         templates.py (all prompts, separate from logic)
│   ├── schemas/         agent_outputs.py (structured LLM outputs), api.py (REST models)
│   ├── services/        llm.py (Groq), demo_llm.py, observability.py (Langfuse), workflow_service.py,
│   │                    report_export.py (MD/PDF), container.py
│   ├── db/              checkpoints.py (SqliteSaver), workflow_store.py (history + events)
│   ├── api/             main.py (app factory), routes/{health,workflows}.py
│   ├── config.py        environment-based settings
│   └── logging_config.py   secret-redacting log filter
├── frontend/            app.py, api_client.py, ui.py, views/ (7 pages)
├── tests/               44 tests, all external services mocked
├── sample_data/         ai_industry_2020_2025.csv / .xlsx (synthetic, fictional companies)
├── scripts/             setup / start / run_tests (.ps1 + .sh), demo_workflow.py, generate_sample_data.py
├── .env.example  .gitignore  requirements.txt  pytest.ini
```

---

## Setup and run

### Windows (PowerShell)

```powershell
cd "C:\Users\Admin\OneDrive\Documents\Desktop\Agent_Hive"
# If scripts are blocked:  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\scripts\setup.ps1        # creates .venv, installs requirements, creates .env if missing
notepad .env               # add GROQ_API_KEY and TAVILY_API_KEY (optional: Langfuse keys)
.\scripts\run_tests.ps1    # 44 tests, no API credits used
.\scripts\start.ps1        # opens two windows: API :8000 and frontend :8501
```

Manual equivalent:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env
# terminal 1
cd backend; ..\.venv\Scripts\python -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000
# terminal 2 (project root)
.\.venv\Scripts\python -m streamlit run frontend\app.py --server.port 8501
```

### macOS / Linux

```bash
./scripts/setup.sh && .venv/bin/python -m pytest && ./scripts/start.sh
```

URLs: **Frontend** http://localhost:8501 · **API docs (Swagger)** http://127.0.0.1:8000/docs · **Health** http://127.0.0.1:8000/api/health

### API keys

| Variable | Needed for | Get it from | If missing |
|---|---|---|---|
| `GROQ_API_KEY` | All LLM reasoning (plan, extraction, analysis choice, writing, review) | https://console.groq.com/keys | **Demo LLM**: deterministic rules and a template report, labelled *DEMO MODE* in the report and the UI |
| `TAVILY_API_KEY` | Live web research | https://app.tavily.com | **Mock search**: placeholder results titled `[DEMO SOURCE n]` with `example.com` URLs |
| `LANGFUSE_PUBLIC_KEY` + `LANGFUSE_SECRET_KEY` | Tracing | https://cloud.langfuse.com | Observability disabled. The health endpoint and sidebar say so |

All keys go in `.env` in the project root. The frontend never receives them. Set `LLM_MODE=live` or
`SEARCH_MODE=live` to fail fast instead of falling back to demo mode. With a live key, an API failure is retried a
bounded number of times and then reported. AgentHive **never silently switches to mock output**.

---

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Status, providers, demo mode, Langfuse status, missing keys |
| POST | `/api/workflows` | Start a workflow (multipart: `request`, optional `file`) → `202 {workflow_id}` |
| GET | `/api/workflows` | Execution history |
| GET | `/api/workflows/{id}` | Status, plan, pending nodes, counters, errors, metadata |
| GET | `/api/workflows/{id}/agents` | Per-agent status, the real event timeline, reviewer feedback |
| GET | `/api/workflows/{id}/research` | Research tasks, sources, findings |
| GET | `/api/workflows/{id}/analysis` | Dataset profile, Pandas results, chart data |
| GET | `/api/workflows/{id}/charts/{name}` | Chart PNG |
| GET | `/api/workflows/{id}/report` | Current draft, final report, review and human feedback |
| GET | `/api/workflows/{id}/report/download?format=md\|pdf` | Download |
| POST | `/api/workflows/{id}/approval` | `{"decision": "approve"\|"reject", "comment"?}` |
| POST | `/api/workflows/{id}/feedback` | `{"feedback": "..."}`: request changes |
| POST | `/api/workflows/{id}/resume` | Resume an interrupted run from its checkpoint |

Status codes: `202` accepted · `404` unknown workflow · `409` wrong state (e.g. approving a running workflow,
revision limit reached) · `413` file too large · `415` unsupported file type · `422` validation / invalid dataset.

Script demo (backend running): `python scripts/demo_workflow.py --approve`

---

## Langfuse setup

1. Create a project at https://cloud.langfuse.com (or self-host) and copy its public and secret keys.
2. Put `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_HOST` in `.env`, then restart the API.
3. Each workflow uses a deterministic trace ID (`create_trace_id(seed=workflow_id)`), so the first run and every
   resume after approval appear in **one trace**, grouped by `session_id = workflow_id`. Inside it:
   - `agent.supervisor`, `agent.researcher`, … spans (input task, output summary, duration, errors)
   - `tool.tavily_search` and `tool.pandas_analysis` tool spans
   - LLM generations (model, tokens, latency), captured by the LangChain `CallbackHandler`

   The trace ID is shown in Agent Activity.

---

## Testing

```bash
python -m pytest -v
```

The tests use a scripted LLM and a fake search service, so they cost nothing. They cover:
- supervisor planning
- routing for research-only, data-only and combined requests, including proof of parallel fan-out
- researcher structure, dropping unsupported claims and Tavily failure
- exact Pandas calculations
- writer prompt contents
- reviewer approval, and automated checks overriding an LLM approval
- the revision loop, the max-review escalation and the recursion limit
- **checkpoint survival across a simulated API restart**
- **crash mid-run → resume without re-running completed agents**
- approve, request changes and reject
- all API endpoints and status codes
- LLM failure, total and partial search failure, bounded Groq retries, timeout, secret redaction and the
  disabled-Langfuse no-op

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Frontend says "Cannot reach the AgentHive API" | Start the backend first, from the `backend/` folder. Check http://127.0.0.1:8000/api/health. For another host or port, set `AGENTHIVE_API_URL` before starting Streamlit |
| Yellow **Demo mode** banner | `GROQ_API_KEY` / `TAVILY_API_KEY` not set in `.env`. Restart the API after editing |
| `database is locked` or odd SQLite errors on a OneDrive folder | OneDrive sync can lock SQLite files. Set `DATA_DIR=C:\AgentHiveData` (any non-synced folder) in `.env` |
| Groq `429` / rate limits | Retried twice with backoff, then reported as an error. Wait, or choose a smaller `GROQ_MODEL` |
| Workflow stuck as `interrupted` after a restart | Open **Approval and Review** → *Resume from checkpoint*, or `POST /api/workflows/{id}/resume` |
| Reviewer keeps asking for revisions | After `MAX_REVIEW_ATTEMPTS`, the draft goes to you with the open issues listed |
| `pip install` fails on pandas | Use Python 3.11–3.13 (`python --version`) |
| PowerShell won't run the scripts | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |

## Limitations

- In demo mode the narrative is template-based and the research "findings" are placeholder text. Only the
  dataset figures are real. Add the Groq and Tavily keys for real output.
- The Reviewer's number check covers the **Data Analysis** section. It accepts values within ±0.5 % of a computed
  value, to allow for rounding.
- Runs execute in background threads inside the API process. One API process is assumed; scale out with a task queue.
- No authentication. The API binds to localhost; add auth before exposing it on a network.
- The sample dataset is synthetic and uses fictional companies.
