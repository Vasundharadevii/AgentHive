# AgentHive — Supervisor-Led Multi-Agent AI Platform

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Agents-1C3C3C)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-61DAFB?logo=react&logoColor=black)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)

AgentHive turns a single complex business request into coordinated work done by specialist AI agents. A **Supervisor** plans the task and routes it through a **LangGraph** state graph; a **Researcher** and a **Data Analyst** work in parallel, a **Writer** drafts the report, a **Reviewer** checks it, and a **human** approves, requests changes or rejects it before anything is finalized.

> *"Research the latest developments in the AI industry, analyze the uploaded dataset, identify important trends and prepare a professional business report."*

## Key Features

- **Hub-and-spoke multi-agent orchestration** — the Supervisor is the only node with conditional edges; specialists fan out in parallel and fan back in.
- **Human-in-the-loop approval** — LangGraph interrupts pause the workflow until a reviewer approves, revises or rejects.
- **Durable execution** — every step is checkpointed to SQLite, so paused or crashed workflows resume where they stopped.
- **Real tool use via MCP** — file system, documents, terminal and browser tools exposed through the Model Context Protocol, with a security policy that asks before risky actions.
- **Data analysis & reporting** — Pandas/Matplotlib analysis of uploaded datasets and exportable PDF/Markdown reports.
- **Safety** — secret redaction, path sandboxing and command allow-listing, covered by automated tests.
- **Observability** — optional Langfuse tracing of every LLM call and agent step.

## Tech Stack

| Layer | Technologies |
|---|---|
| Agents & orchestration | LangGraph, LangChain Core, Model Context Protocol (MCP) |
| LLMs | Groq (Llama models), Ollama (local) |
| Tools | Tavily web search, Pandas, NumPy, Matplotlib, Playwright, PyPDF, python-docx |
| Backend | FastAPI, Uvicorn, Pydantic, SQLite (checkpoints & history) |
| Frontend | React + Vite, Streamlit dashboard |
| Quality & ops | Pytest, Langfuse tracing |

## Architecture

```mermaid
flowchart LR
    UI[React / Streamlit UI] -->|REST| API[FastAPI backend]
    API --> G
    subgraph G[LangGraph StateGraph]
        S((Supervisor)) --> RE[Researcher] & AN[Data Analyst]
        RE & AN --> S
        S --> WR[Writer] --> S
        S --> RV[Reviewer] --> S
        S --> HA{{Human approval}} --> S
    end
    RE -.-> T[(Tavily)]
    AN -.-> P[(Pandas)]
    G -.-> C[(SQLite checkpoints)]
    G -.-> L[(Groq / Ollama)]
```

## Project Structure

```
backend/app/       agents, graph, assistant_graph, mcp_layer, security, services, api
frontend/          Streamlit dashboard
frontend-react/    React (Vite) client
tests/             pytest suite (routing, specialists, HITL, security policy, MCP servers)
scripts/           setup, start and demo scripts
docs/GUIDE.md      detailed usage and design guide
```

## Getting Started

```bash
git clone https://github.com/Vasundharadevii/AgentHive.git
cd AgentHive
python -m venv .venv && .venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                                  # add your GROQ_API_KEY / TAVILY_API_KEY
cd backend && uvicorn app.api.main:app --reload      # API on :8000
streamlit run frontend/app.py                         # UI on :8501 (second terminal, project root)
```

Windows users can run `scripts\setup.ps1` then `scripts\start.ps1`. Run the tests with `pytest`.

See **[docs/GUIDE.md](docs/GUIDE.md)** for the full walkthrough, workflow paths and API reference.

## Author

**Vasundhara Devi Somarouthu** — [GitHub](https://github.com/Vasundharadevii) · [LinkedIn](https://www.linkedin.com/in/vasundharadevisomarouthu)
