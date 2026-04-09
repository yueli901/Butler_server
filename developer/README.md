# Butler

An AI-native household inventory system. Users interact via natural language (voice/text), and an agent interprets intent, generates code, and executes it in a sandboxed environment to manage inventory data.

## How It Works

```
User (voice / text)
  → iPhone app (frontend)
  → API server (orchestrator)
  → Agent (LLM-powered agentic loop)
  → Docker sandbox (isolated Python execution)
  → Result validated + applied
  → Response back to user
```

## Architecture (Current — Single Server)

```
┌─────────────────────────────────────────────────────┐
│              Server (178.104.150.33)                 │
│                                                      │
│  ┌──────────┐    ┌──────────┐    ┌───────────────┐  │
│  │ FastAPI   │───▶│ Agent    │───▶│ Docker        │  │
│  │ :8000     │    │ Workflow │    │ Sandbox       │  │
│  │           │◀───│          │◀───│ (ephemeral)   │  │
│  └──────────┘    └──────────┘    └───────────────┘  │
│                                                      │
│  Data: main_server/data/user_xxx/*.csv               │
│                                                      │
└─────────────────────────────────────────────────────┘
        ▲
        │ HTTP API
        │
┌───────┴───────┐
│  iPhone App   │  ← voice/text input, display results
│  (frontend)   │
└───────────────┘
```

## The Agentic Loop

```
user request
  → plan: decompose into steps           (LLM)
  → review plan: check + correct          (LLM)
  → for each step:
      → generate Python code              (LLM — sees plan, logs, current data)
      → run in Docker sandbox             (isolated, no network, read-only input)
      → if error → retry with error feedback
      → apply changes to working copy
      → update plan, append to log
  → aggregate diff (deterministic)
  → compose message                       (LLM — clean user-facing response)
  → apply to real workspace
```

## Server Setup

```bash
# On the server (178.104.150.33):
cd main_server

# 1. Build the Docker sandbox image
cd sandbox && ./build.sh && cd ..

# 2. Set OpenAI API key
export OPENAI_API_KEY="sk-..."

# 3. Install dependencies
pip install fastapi uvicorn

# 4. Start the API server
uvicorn server.api:app --host 0.0.0.0 --port 8000
```

## iPhone App

The app connects to `http://178.104.150.33:8000` by default. Build and install via Xcode from `iphone_frontend/`.

```
iPhone app → POST /request → FastAPI → agent loop → Docker sandbox → diff → apply
iPhone app ← GET /request/{id} (poll) ← status / summary / diff
```

## Repository Structure

```
butler/
├── README.md
├── main_server/                 # Agent workflow server (Python + Docker)
│   ├── WORKFLOW.md              #   Workflow documentation
│   ├── server/                  #   FastAPI server
│   ├── app/                     #   Orchestrator, agent interface, sandbox runner
│   ├── prompts/                 #   LLM system prompts
│   ├── sandbox/                 #   Dockerfile + entry script
│   ├── data/                    #   User workspaces (CSV)
│   └── runtime/requests/        #   Per-request execution records
├── iphone_frontend/             # iOS app (Swift, SwiftUI, SwiftData)
│   ├── Butler/                  #   App source
│   └── Butler.xcodeproj/
└── Secrets.xcconfig.example     # Template for API keys
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | Swift, SwiftUI, SwiftData |
| Agent | Python, OpenAI API (gpt-4.1) |
| Sandbox | Docker (Python 3.11, pandas, numpy, scipy) |
| Data | CSV (items.csv, shopping.csv per user) |
| Voice | Apple Speech / OpenAI Whisper |
