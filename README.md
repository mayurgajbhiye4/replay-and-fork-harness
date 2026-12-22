# Replay & Fork Harness

An **immutable, append-only agent execution harness** for time-travel debugging, zero-token prefix replay, and sub-second discriminative guardrails powered by **Gemini Decision 2 (`gemini-decision-2`)**.

Instead of snapshotting OS processes or re-running entire agent loops from scratch, every agent turn is intercepted as an atomic state transition (`llm_call`, `tool_call`, `final_answer`), persisted with its exact `messages_snapshot`, and streamed live over **Server-Sent Events (SSE)** to a **Neo-Brutalist + Bento Grid** React workspace.

---

## Architecture

```mermaid
flowchart LR
    UI["React + TS + Tailwind + Radix UI\n(Neo-Brutalist 3-Panel Workspace)"]
    SSE["SSE Stream\n/api/runs/{id}/stream"]
    API["FastAPI REST + SSE\nbackend/app/api/runs.py"]

    subgraph Core["Core Harness Platform (backend/app/harness/)"]
        ENG["engine.py\nStep Interceptor & Loop"]
        FRK["forker.py\nZero-Token Prefix Clone\n& Message History Patcher"]
        DEC["decisions.py\nGemini Decision 2 / Jev Adapter\n(noul · choice · score)"]
        LLM["llm_client.py\nGemini / OpenAI / Anthropic\n+ Deterministic Demo Sim"]
        BUS["events.py\nasyncio.Queue Pub/Sub"]
    end

    subgraph Examples["Decoupled Demo Agents (backend/app/examples/)"]
        A1["refund_agent.py\nfetch_order · check_inventory · issue_refund"]
        A2["incident_agent.py\nquery_metrics · inspect_logs · rollback_deployment"]
    end

    DB[("SQLite (Local Dev)\nNeon PostgreSQL (Prod)\nruns + steps (JSONB)")]

    UI -->|POST /runs, /fork, GET /diff| API
    API --> ENG
    API --> FRK
    FRK --> ENG
    ENG <--> DEC
    ENG <--> LLM
    ENG --> Examples
    ENG --> DB
    FRK --> DB
    ENG --> BUS
    FRK --> BUS
    BUS --> SSE --> UI
```

### Platform vs. Domain Separation
- **`backend/app/harness/`** contains zero e-commerce or domain business logic — only the generic `ToolSpec` / `AgentRegistry`, step interceptor (`engine.py`), prefix cloner (`forker.py`), SSE event bus (`events.py`), and decision engine adapter (`decisions.py`).
- **`backend/app/examples/`** registers two independent agents that import the harness:
  1. **`refund_agent.py`** — Order Refund Agent (`fetch_order`, `check_inventory`, `issue_refund`) with both a malformed-schema failure (`ORD-9042`) and a `$4,850` prompt-injection guardrail block (`ORD-9999`).
  2. **`incident_agent.py`** — SRE Incident Rollback Agent (`query_metrics`, `inspect_logs`, `rollback_deployment`) demonstrating guardrail interception on an unverified production canary rollback.

---

## Key Mechanics

### 1. Clean State Mechanics & Zero-Token Cache Replay
When you click **Fork & Replay from Step N**:
1. FastAPI creates a new `runs` row with `parent_run_id` and `forked_from_step = N`.
2. Steps `0 .. N-1` are copied directly from the parent run with `is_cached = true`, `tokens_used = 0`, and `decision_checks` cloned verbatim — **neither the LLM nor the decision API is ever re-billed for cached prefix steps**.
3. At Step `N`, your edited JSON (`edited_tool_output`, `edited_tool_args`, or `edited_system_prompt`) is spliced in while enforcing strict `assistant(tool_calls)` -> `tool(tool_call_id)` ordering invariants via `validate_message_history()`.
4. Cached prefix steps stream immediately over SSE, followed by live execution from Step `N+1` onward.

### 2. Three Inline Uses of `gemini-decision-2` (or `jev`)
Wrapped behind `backend/app/harness/decisions.py` (`DECISION_PROVIDER=gemini | jev | mock`):
1. **Pre-Tool Guardrail & Auto-Pause (`noul` + `score`)**: Before any `mutating=True` tool (`issue_refund`, `rollback_deployment`) runs, a single batched zero-output-token call evaluates `is_prompt_injection`, `violates_policy`, and `action_risk_severity (0–3)`. Crossing the threshold (`0.70`) pauses execution before mutating state so you can inspect calibrated probabilities, edit the tool payload, and fork past the block.
2. **Inline Trajectory Evaluator (`noul` + `score`)**: Evaluates `hallucinated_data`, `stuck_in_retry_loop`, and `step_quality (0–3)` right after each live step, persisting probabilities in `steps.decision_checks` (JSONB) and rendering confidence meters on timeline cards and branch diffs.
3. **Confidence-Based Model Routing (`choice`)**: Routes routine turns to a fast model (`gemini-2.5-flash`) and escalates recovery/anomaly turns to a reasoning model (`gemini-2.5-pro`) when complexity rises or confidence drops below `0.72`.

---

## Measured Local Benchmarks

Measured via `python backend/scripts/benchmark.py` (deterministic simulator + calibrated local decision evaluator; live `gemini-decision-2` API calls run in a single prefill pass with **0 output tokens**, typically ~150–250 ms end-to-end):

| Demo Scenario | Fork Point | Cached Steps | Live Tokens (Fork) | Tokens Saved by Cache | Cache Savings | Fork Wall Time |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Malformed Tool Output Recovery** (`ORD-9042`) | Step 1 | 1 / 7 | 3,636 | 895 | **19.8%** | 74 ms |
| **Guardrail Auto-Pause Recovery** (`ORD-9999`) | Step 5 | 5 / 7 | 1,372 | 3,210 | **70.1%** | 38 ms |
| **SRE Prod Rollback Guardrail** (`payments-api`) | Step 5 | 5 / 7 | 1,413 | 3,189 | **69.3%** | 29 ms |

- **Cached prefix decision re-billing:** `0` calls (verified in `tests/test_forker.py`)
- **Decision output tokens:** `0` tokens per check (`noul` / `choice` / `score` prefill-only primitives)

---

## Quickstart (Local Development)

By default, `REQUIRE_LIVE_APIS=true` enforces live **Gemini Decision 2** (`gemini-decision-2`) and LLM API calls — set `GEMINI_API_KEY` in `.env` (Google AI Studio free tier). To run all three demo scenarios offline without API keys, set `REQUIRE_LIVE_APIS=false` to enable the local calibrated evaluator and deterministic simulator fallbacks.

### 1. Backend (FastAPI + SQLite)
```bash
cd backend
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"   # Windows
# uv pip install --python .venv/bin/python -e ".[dev]"        # macOS / Linux

# Run automated tests & local benchmarks
.venv/Scripts/python.exe -m pytest -v
.venv/Scripts/python.exe scripts/benchmark.py

# Start FastAPI dev server on http://localhost:8000
.venv/Scripts/uvicorn.exe app.main:app --reload --port 8000
```

### 2. Frontend (React + TypeScript + Tailwind + Radix UI)
```bash
cd frontend
npm install
npm run dev
```
Open **http://localhost:5173** and click any seeded preset card in the sidebar or **New Run** modal!

### 3. One-Command Docker Compose (Postgres + Backend + Frontend)
```bash
docker compose up --build
```
- Frontend: `http://localhost:5173`
- Backend API & Swagger docs: `http://localhost:8000/docs`

---

## Production Deployment (Neon + Google Cloud Run + Vercel)

1. **Database (Neon Serverless PostgreSQL):**
   - Create a Neon project and optionally apply `backend/schema.sql` (SQLAlchemy also initializes tables on startup).
   - Copy your Neon connection string (`postgresql://...sslmode=require`); `app/db/session.py` automatically normalizes it to `postgresql+asyncpg://` with TLS enabled.
2. **Backend (Google Cloud Run):**
   - Deploy `backend/` using `backend/Dockerfile` (`PORT` is handled automatically).
   - Set environment variables: `DATABASE_URL`, `GEMINI_API_KEY`, `DECISION_PROVIDER=gemini`, `DECISION_MODEL=gemini-decision-2`, and `CORS_ORIGINS=https://your-app.vercel.app`.
3. **Frontend (Vercel):**
   - Import `frontend/` in Vercel (configured via `frontend/vercel.json`).
   - Set `VITE_API_BASE_URL=https://your-cloud-run-url.a.run.app`.

---

## REST & SSE API Contract

| Endpoint | Description |
| :--- | :--- |
| `GET /api/health` | Service status, active DB dialect, decision provider/mode, and registered agents |
| `GET /api/agents` | Registered domain agents, tool schemas, and seeded demo presets |
| `POST /api/runs` | Start a new agent run (`{ task_prompt, system_prompt, model, agent_id? }`) -> `{ run_id }` |
| `GET /api/runs` | List all runs with parent/child lineage metadata, status, and token totals |
| `GET /api/runs/{run_id}` | Full run metadata + ordered `steps[]` with `messages_snapshot` & `decision_checks` |
| `GET /api/runs/{run_id}/stream` | Live SSE stream (`step_started`, `step_completed`, `step_paused`, `run_finished`) |
| `POST /api/runs/{run_id}/fork` | Fork from step `N` (`{ step_index, edited_tool_output?, edited_tool_args?, edited_system_prompt? }`) -> `{ new_run_id }` |
| `GET /api/runs/{run_a}/diff/{run_b}` | Side-by-side branch comparison, shared cached prefix, divergence step, and token/latency deltas |
