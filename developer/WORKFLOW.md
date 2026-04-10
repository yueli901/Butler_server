# Agent Workflow

## Pipeline

```
init → plan → review plan → execute loop (adaptive) → stamp updated_at → diff → apply → compose message
```

## Data Files

Per workspace at `data/workspaces/<workspace_id>/`:

| File | Columns | Notes |
|---|---|---|
| `items.csv` | name, quantity, unit, location, expiry_date, low_stock_threshold, category, tags, updated_at, notes | Rows never deleted; "delete" = qty 0 |
| `shopping.csv` | name, shopping_qty, unit, updated_at, _version | Rows never deleted; "remove" = shopping_qty 0 |
| `items_metadata.json` | Generated summary of items.csv | Regenerated after every step |
| `shopping_metadata.json` | Generated summary of shopping.csv | Regenerated after every step |

## Shared Context

`prompts/context.md` is injected into plan.md, review_plan.md, and step.md via `{context}` placeholder. Contains: data schema, intent rules, execution model. Filled with `{today}` and `{language}` at runtime. Injected once per LLM call, never accumulated.

## Directory Per Request

```
runtime/requests/<id>/
├── request.json
├── plan.json
├── log.jsonl
├── final_diff.json
├── result.json
├── workspace/
│   ├── items.csv
│   ├── shopping.csv
│   ├── items_metadata.json
│   └── shopping_metadata.json
└── runs/<step_id>/
    ├── input/   (items.csv, shopping.csv, task.py)
    └── output/  (items.csv, shopping.csv)
```

---

## log.jsonl — Lifecycle

`log.jsonl` is the execution log. One JSON line per event, appended in order. It is:
- Read by the step agent via `{log}` placeholder (so each step sees all prior events)
- Read by compose_message for the final user-facing summary
- Stored in the request directory for audit

### When log is created

The file does not exist at init. It is created on the first `append_log()` call.

### Events appended at each stage

**Stage 1 (Plan) — if noop:**
```json
{"event": "noop", "reason": "plain-language reason from plan intent"}
```
Pipeline exits immediately after this. No further events.

**Stage 3 (Execute loop) — per step iteration:**

On success (sandbox exit 0):
```json
{"event": "step_done", "step_id": 1, "changed_files": ["items.csv"], "stdout": "燕麦奶已增加4瓶 (max 500 chars)"}
```

On failure with retries remaining (sandbox exit non-0, attempt < 3):
```json
{"event": "step_error", "step_id": 1, "attempt": 1, "stderr": "Traceback... (max 500 chars)", "stdout": "(max 500 chars)"}
```

On final failure (all 3 attempts exhausted):
```json
{"event": "step_failed", "step_id": 1, "stderr": "Traceback... (max 500 chars)", "stdout": "(max 500 chars)"}
```

**Stages 4-5 (Post-loop, Compose) — no log events appended.**

### Example log.jsonl for a 2-step request where step 1 fails once then succeeds

```
{"event":"step_error","step_id":1,"attempt":1,"stderr":"KeyError: 'quantiy'","stdout":""}
{"event":"step_done","step_id":1,"changed_files":["items.csv"],"stdout":"燕麦奶已增加4瓶，现在共10瓶"}
{"event":"step_done","step_id":2,"changed_files":["shopping.csv"],"stdout":"已从购物清单删除燕麦奶"}
```

### What the step agent sees

The `{log}` placeholder in step.md is filled with the raw contents of `log.jsonl` (or `"(no previous steps)"` if the file doesn't exist). On retry, the agent sees its own `step_error` event and can fix the code accordingly.

---

## LLM API Calls — Exact Messages

### Call 1: make_plan()

**When:** Always (first call in pipeline).

```
messages = [
  {
    "role": "system",
    "content": "<context.md with {today}, {language} filled>\n\n# YOUR TASK\n<plan.md body>"
  },
  {
    "role": "user",
    "content": "CURRENT UP-TO-DATE DATA METADATA (reflects all changes from previous steps):\n<items_metadata.json + shopping_metadata.json as combined JSON>\n\nUSER REQUEST:\n<user's raw request text>"
  }
]
```

**LLM returns:** JSON plan.

```json
{
  "type": "execute" | "noop",
  "intent": "plain-language interpretation",
  "steps": [
    {"id": 1, "description": "...", "status": "pending"},
    ...
  ]
}
```

**If `type == "noop"`:** Pipeline exits. Returns `{all_steps_done: true, message: intent}`. No further LLM calls.

**If `type == "execute"`:** Proceeds to Call 2.

---

### Call 2: review_plan()

**When:** Always (after Call 1, when type is not noop).

```
messages = [
  {
    "role": "user",
    "content": "<review_plan.md with {context}, {request}, {plan} filled>"
  }
]
```

Expanded, this is one user message containing:
```
<context.md with {today}, {language} filled>

# YOUR TASK
Review this plan against the original user request. Apply the INTENT RULES from the context above.

USER REQUEST:
<user's raw request text>

PLAN:
<plan JSON from Call 1>

Check:
1. Does the plan cover ALL parts of the user's request? Nothing missed?
2. Is the type correct (execute/noop)?
3. Are quantities and units correct (after any self-corrections)?
4. Is mode correct? "add" / bare mention = add to existing. "set to" = set.
5. Shopping list: "add to shopping list" = append/update shopping.csv. "remove from shopping list" = set shopping_qty to 0 (no row deletion).
6. Are there extra actions not asked for?
7. Is each step description a clear, unambiguous sentence?
8. If the request needs data the metadata may not cover, is there a query step before the mutation step?

If the plan is correct, respond with exactly: APPROVED
If the plan needs changes, return the corrected plan JSON only.
```

**LLM returns:** Either the exact string `APPROVED`, or a corrected plan JSON.

**If corrected:** Replaces plan.json. Proceeds to execute loop with corrected plan.

---

### Call 3: generate_step_code() — repeated per step

**When:** For each step with `status == "pending"` in the plan, in order. Loop runs up to `MAX_LOOP_ITERATIONS` (20) iterations total.

```
messages = [
  {
    "role": "system",
    "content": "<context.md with {today}, {language} filled>\n\n# YOUR TASK\nYou are executing ONE step of a plan...\n\nCURRENT STEP:\n<current step JSON>\n\nFULL TASK LIST:\n<full plan JSON with current statuses>\n\nPREVIOUS STEPS LOG (stdout and results from earlier steps — use this to inform your code):\n<contents of log.jsonl, or '(no previous steps)'>\n\n# CODE REQUIREMENTS\n...\n# RULES\n...\n# OUTPUT FORMAT\n..."
  },
  {
    "role": "user",
    "content": "CURRENT UP-TO-DATE DATA METADATA (reflects all changes from previous steps):\n<items_metadata.json + shopping_metadata.json as combined JSON>"
  }
]
```

**LLM returns:** A fenced `python` code block (required). Optionally preceded by a fenced `json` block with `{"pending_steps": [...]}` to replace all remaining pending steps.

**After LLM returns:**
1. Extract Python code → save as `task.py`.
2. Run in Docker sandbox (`--network none`, CSVs copied to output/, code runs with cwd=output/).
3. **If success:**
   a. Copy changed CSVs (items.csv, shopping.csv only) back to workspace.
   b. Regenerate metadata JSONs.
   c. If `pending_steps` JSON was present: replace all remaining pending steps — **only on success**.
   d. Step status → `"done"`. Log `step_done` event.
4. **If failure, retries remaining** (up to `MAX_RETRIES_PER_STEP=2` retries, 3 total attempts):
   a. Log `step_error` event (includes stderr, stdout, attempt number).
   b. Step stays `"pending"` with `_retry_count` incremented.
   c. Next loop iteration picks the SAME step again — `generate_step_code()` is called again with the updated log (agent sees the error and writes fixed code).
5. **If failure, no retries left:**
   a. Step status → `"failed"`. Log `step_failed` event.
   b. Next loop iteration picks the next pending step. That agent sees the failure in `{log}` and can output `{"pending_steps": []}` to terminate gracefully.
6. Save plan.json.

**No separate retry prompt.** Retries use the same `generate_step_code()` call (full context.md + step.md). The agent sees the prior failure in `{log}` and fixes its code accordingly. This is stronger than a lightweight retry prompt because the agent has full domain context.

**Step statuses:** `"pending"` → `"done"` (on success) or `"failed"` (after 3 attempts). No other statuses.

**Log events:**
- `step_done` — success: `{event, step_id, changed_files, stdout}`
- `step_error` — retriable failure: `{event, step_id, attempt, stderr, stdout}`
- `step_failed` — final failure: `{event, step_id, stderr, stdout}`

**Loop continues** to next pending step. **Loop ends** when:
- No more steps with `status == "pending"` remain, OR
- `iteration >= MAX_LOOP_ITERATIONS` (20)

---

### Post-loop processing (no LLM calls)

After execute loop ends, check `all_done` = every step has status `"done"`.

**If all_done:**
1. **Stamp updated_at:** Compare original workspace `items.csv` vs working copy row-by-row. Changed rows get `updated_at` = server timestamp.
2. **Aggregate diff:** `diff_run(user_workspace, working_ws)` → structured diff.
3. **Apply:** If `NOT dry_run AND has_diffs` → copy CSVs to workspace, regenerate metadata.

**If any step failed:** Skip stamp, diff, and apply entirely. Nothing changes in user data.

---

### Call 4: compose_message()

**When:** ALWAYS runs — success, failure, or noop. Summarises the entire request outcome for the user.

```
messages = [
  {
    "role": "user",
    "content": "<compose_message.md with {request}, {diff}, {log}, {language} filled>"
  }
]
```

Where:
- `{request}` = user's original request text
- `{diff}` = human-readable diff text (or "(no changes)" if all_done is false)
- `{log}` = full contents of `log.jsonl` — all step_done, step_error, step_failed events
- `{language}` = user's language preference

**LLM returns:** Plain text message (under 3 sentences). Saved to `result.json` as `message` field.

---

## Final Result

Saved to `result.json`:

```json
{
  "request": "<original request>",
  "user": "<workspace_id>",
  "all_steps_done": true,
  "applied": true,
  "plan": {"type": "execute", "steps": [...]},
  "diff": [{"file": "items.csv", "added": [], "modified": [...], ...}],
  "message": "<composed message>",
  "timing": [...],
  "total_ms": 5400
}
```

---

## Stage Tracking (API)

`GET /request/<id>` returns a `stage` field updated in real-time:

| Stage | Meaning |
|---|---|
| `null` | Queued / completed / failed |
| `"planning"` | Call 1 (make_plan) |
| `"executing"` | Execute loop started |
| `"executing:<description>"` | Running a specific step |
| `"reviewing"` | Computing diff |
| `"composing"` | Call 4 (compose_message) |

---

## Authentication

Token-based auth via `app/user_store.py`. Users are identity records; data lives in workspaces.

```
POST /auth/register   → {"email", "password", "name"} → {"email", "needs_verification": true}
POST /auth/verify     → {"email", "code"}             → {"user_id", "email", "name", "token"}
POST /auth/login      → {"email", "password"}         → {"user_id", "email", "name", "token"}
GET  /auth/me         → (Bearer token)                → {"user_id", "email", "name"}
```

All other endpoints require `Authorization: Bearer <token>` header. Workspace-scoped endpoints require an explicit `workspace_id` in the URL or body.

Password hashing: PBKDF2-SHA256, 600k iterations, 32-byte random salt. Tokens: `secrets.token_urlsafe(32)`, rotated on each login.

---

## Undo & Snapshots

### Per-request undo

Before the execute loop, `main.py` saves a copy of the target workspace to `runtime/requests/<id>/pre_snapshot/`. The undo API restores from this snapshot.

```
POST /request/<request_id>/undo
```

Nuclear overwrite: copies `pre_snapshot/*.csv` back to the original workspace directory (typically `data/workspaces/<workspace_id>/`), then regenerates metadata. Frontend shows an "Undo" button on completed tasks that had changes.

### Daily snapshots

At 03:00 server time daily, a background scheduler runs `snapshot_manager.run_daily_maintenance()`:

1. For each managed workspace, copies `*.csv` to `<workspace_dir>/snapshots/YYYY-MM-DD/`
2. Deletes snapshots older than 45 days
3. Auto-tags `low_stock/expired/near_expiry` in `items.csv`

```
GET  /workspaces/{workspace_id}/snapshots          → {"snapshots": ["2026-04-09", ...]}  (Bearer token)
POST /workspaces/{workspace_id}/snapshots/restore  → body: {"date": "YYYY-MM-DD"}         (Bearer token)
```

Restore is nuclear overwrite: replaces all CSVs in the workspace with the snapshot. Frontend: Settings → Restore Backup → pick a date.

### Snapshot layout

```
data/workspaces/<workspace_id>/
├── items.csv
├── shopping.csv
├── items_metadata.json
├── shopping_metadata.json
└── snapshots/
    ├── 2026-04-09/
    │   ├── items.csv
    │   └── shopping.csv
    ├── 2026-04-08/
    │   └── ...
    └── ...
```

---

## Commands

```bash
python3 app/main.py -r "四瓶燕麦奶" --dry-run
python3 app/test_scenarios.py
python3 app/generate_test_data.py
python3 app/csv_metadata.py [workspace_dir]
python3 -m app.snapshot_manager daily             # manual daily snapshot
python3 -m app.snapshot_manager list workspaces/ws_12345678
python3 -m app.snapshot_manager restore workspaces/ws_12345678 2026-04-08
cd sandbox && ./build.sh
uvicorn server.api:app --reload
```
