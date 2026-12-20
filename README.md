# Butler Server

Agent-based household inventory management server. Receives natural language requests, decomposes them into steps via LLM, executes Python code in a Docker sandbox, and returns clean results.

## How It Works

```
User request (voice/text from app)
  → POST /request
  → Plan: decompose into steps              (LLM)
  → Review plan: check + correct            (LLM)
  → For each step:
      → Generate Python code                (LLM — sees plan, logs, metadata)
      → Run in Docker sandbox               (isolated, no network)
      → If error → retry with full context  (up to 3 attempts)
      → Apply changes to working copy
  → Stamp updated_at (deterministic)
  → Diff + apply to target workspace
  → Compose message                         (LLM — clean user-facing summary)
  → Return to app
```

## Architecture

```
┌───────────────────────────────────────────────┐
│  FastAPI :8000                                │
│                                               │
│  Auth ──→ Plan ──→ Review ──→ Execute loop    │
│                                  │            │
│                           Docker sandbox      │
│                           (ephemeral, no net)  │
│                                               │
│  Data: data/workspaces/<ws_id>/items.csv      │
│        data/workspaces/<ws_id>/shopping.csv   │
│  Snapshots: data/workspaces/<ws_id>/snapshots/│
│  Requests: runtime/requests/<id>/             │
└───────────────────────────────────────────────┘
```

## Setup

```bash
# 1. Build the Docker sandbox image
cd sandbox && ./build.sh && cd ..

# 2. Set OpenAI API key
export OPENAI_API_KEY="sk-..."

# 3. Install dependencies
pip install fastapi uvicorn

# 4. Start the server
uvicorn server.api:app --host 0.0.0.0 --port 8000
```

## API

**Auth (no token required):**
- `POST /auth/register` — `{email, password, name}` (creates unverified account)
- `POST /auth/verify` — `{email, code}` → `{user_id, token}`
- `POST /auth/login` — `{email, password}` → `{user_id, token}`

**Endpoints (Bearer token required):**
- `GET /workspaces` — list workspaces current user can access
- `POST /workspaces` — create workspace
- `POST /workspaces/join` — join via invite code
- `POST /request` — submit agent request to a workspace (`workspace_id` required)
- `GET /request/{id}` — poll status
- `POST /request/{id}/undo` — restore pre-request snapshot (owner can undo any; creator can undo own; members cannot undo requests older than their join time)
- `GET /workspaces/{workspace_id}/data` — get items + shopping data
- `POST /workspaces/{workspace_id}/sync` — push workspace snapshot from device
- `GET /workspaces/{workspace_id}/snapshots` — list daily backups
- `POST /workspaces/{workspace_id}/snapshots/restore` — restore from backup

## Data

Per workspace, two CSVs:
- `items.csv` — inventory (name, quantity, unit, location, expiry, threshold, category, tags, updated_at, notes)
- `shopping.csv` — shopping list (name, shopping_qty, unit, updated_at, _version)

Items and shopping rows are never deleted — "delete/remove" sets quantity to 0.

Daily snapshots at 03:00, kept 45 days. Each agent request saves a pre-snapshot for atomic undo.

## Structure

```
├── server/         FastAPI endpoints + auth
├── app/            Orchestrator, agent interface, sandbox runner, metadata
├── prompts/        LLM prompts (context.md shared across all stages)
├── sandbox/        Dockerfile + entry script
├── data/           Workspace data + user auth store (gitignored)
├── runtime/        Per-request execution records (gitignored)
└── developer/      Test data, workflow docs, audit samples
```

## Tech Stack

| Component | Technology |
|-----------|-----------|
| API | Python, FastAPI |
| Agent | OpenAI API (gpt-4.1) |
| Sandbox | Docker (Python 3.11 + pandas/numpy/scipy) |
| Auth | PBKDF2-SHA256, token-based |
| Data | CSV files, JSON metadata |

## Meet the author

Built by **Yue Li**, a researcher in urban data science and AI at the University of Cambridge. Papers, code, talks and demos are collected at **[yueli.dev](https://yueli.dev)**.

Project page: [yueli.dev/projects/butler](https://yueli.dev/projects/butler/)
