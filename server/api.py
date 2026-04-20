"""Butler API server — bridges iPhone app to the agent workflow.

Auth:
  POST /auth/register         — create account (email, password, name)
  POST /auth/login            — login (email, password) → token + user_id
  GET  /auth/me               — get current user info

Endpoints (all require Bearer token except /health and /auth/*):
  POST /request               — submit a user request
  GET  /request/{id}          — poll status + result
  POST /request/{id}/undo     — undo a completed request
  GET  /requests              — list recent requests
  GET  /workspace             — get current workspace data
  POST /workspace/sync        — upload workspace snapshot from device
  GET  /snapshots             — list available daily snapshots
  POST /snapshots/restore     — restore workspace from a daily snapshot
  GET  /health                — health check

Run: uvicorn server.api:app --host 0.0.0.0 --port 8000 --reload
"""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Header, UploadFile, File, Form, Request, WebSocket, WebSocketDisconnect, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import REQUESTS_DIR, DEFAULT_LANGUAGE
from app.main import run as run_agent
from app.diff_checker import format_diff_text
from app.snapshot_manager import (undo_request, redo_request, list_snapshots,
                                   restore_snapshot, run_daily_maintenance)
from app.user_store import (register as user_register, login as user_login,
                             validate_token, delete_user, verify_email,
                             resend_verification, request_password_reset,
                             reset_password)
from app.transcriber import transcribe as whisper_transcribe
from app.ws_manager import ws_manager
from app import notifications
from app.notifications import notify as notify_event
from app.workspace_store import (
    create_workspace, list_user_workspaces, rename_workspace,
    delete_workspace, leave_workspace, remove_member, get_workspace_dir,
    check_permission, create_invite, accept_invite, get_members,
    get_user_role, get_member_joined_at,
    get_workspace_settings, update_workspace_settings,
)

app = FastAPI(title="Butler Agent API", version="0.2.0")
app.add_middleware(CORSMiddleware,
                   allow_origins=["https://api.greybay.org", "https://greybay.org"],
                   allow_methods=["*"], allow_headers=["*"])

def _validate_id(value: str, name: str = "id") -> str:
    """Reject path traversal attempts in IDs."""
    if not value or "/" in value or "\\" in value or ".." in value:
        raise HTTPException(400, f"Invalid {name}")
    return value.strip()


# In-memory request tracker (MVP — would be DB in production)
_requests: dict[str, dict] = {}
_lock = threading.Lock()
_last_prune = datetime.now()


def _prune_requests():
    """Remove completed/failed entries older than 1 hour. Called periodically."""
    global _last_prune
    now = datetime.now()
    if (now - _last_prune).total_seconds() < 300:  # Max once per 5 min
        return
    _last_prune = now
    cutoff = (now - timedelta(hours=1)).isoformat()
    stale = [rid for rid, e in _requests.items()
             if e.get("status") in ("completed", "failed")
             and (e.get("completed_at") or "") < cutoff]
    for rid in stale:
        del _requests[rid]
    if stale:
        print(f"[prune] removed {len(stale)} old request entries")

# Per-workspace agent queue — only one agent runs per workspace at a time
_workspace_locks: dict[str, threading.Lock] = {}
_workspace_locks_lock = threading.Lock()


def _get_workspace_agent_lock(workspace_id: str) -> threading.Lock:
    """Get or create a per-workspace lock for serializing agent runs."""
    with _workspace_locks_lock:
        if workspace_id not in _workspace_locks:
            _workspace_locks[workspace_id] = threading.Lock()
        return _workspace_locks[workspace_id]


# ── Rate limiting (SQLite-backed, survives restarts) ──

RATE_LIMIT_WINDOW = 60
RATE_LIMIT_MAX = 5


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(request: Request):
    from app.db import get_db
    ip = _get_client_ip(request)
    now = datetime.now().isoformat()
    cutoff = (datetime.now() - timedelta(seconds=RATE_LIMIT_WINDOW)).isoformat()

    db = get_db()
    row = db.execute("SELECT count, window_start FROM rate_limits WHERE key = ?", (ip,)).fetchone()
    if row:
        if row["window_start"] > cutoff:
            if row["count"] >= RATE_LIMIT_MAX:
                raise HTTPException(429, "Too many attempts. Try again in a minute.")
            db.execute("UPDATE rate_limits SET count = count + 1 WHERE key = ?", (ip,))
        else:
            db.execute("UPDATE rate_limits SET count = 1, window_start = ? WHERE key = ?", (now, ip))
    else:
        db.execute("INSERT INTO rate_limits (key, count, window_start) VALUES (?, 1, ?)", (ip, now))
    db.commit()


# ── Auth dependency ──

def get_current_user(authorization: str = Header(default="")) -> dict:
    """Extract and validate Bearer token."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Unauthorized")
    token = authorization[7:]
    user = validate_token(token)
    if not user:
        raise HTTPException(401, "Unauthorized")
    return user


# ── Models ──

class AuthRegisterRequest(BaseModel):
    email: str
    password: str
    name: str = ""


class AuthLoginRequest(BaseModel):
    email: str
    password: str


class AuthVerifyRequest(BaseModel):
    email: str
    code: str


class AuthForgotPasswordRequest(BaseModel):
    email: str


class AuthResetPasswordRequest(BaseModel):
    email: str
    code: str
    new_password: str


class AgentRequest(BaseModel):
    request_text: str
    workspace_id: str = ""
    language: str = DEFAULT_LANGUAGE


class RequestStatus(BaseModel):
    request_id: str
    status: str  # queued | running | completed | failed
    stage: Optional[str] = None
    summary: Optional[str] = None
    message: Optional[str] = None
    diff_text: Optional[str] = None
    plan: Optional[dict] = None
    changed_files: Optional[list] = None
    timing_ms: Optional[float] = None
    created_at: str = ""
    completed_at: Optional[str] = None


class WorkspaceData(BaseModel):
    items: list[dict]
    shopping: list[dict] = []
    description: str = ""  # Optional summary of what changed (for history)


class RestoreRequest(BaseModel):
    date: str  # YYYY-MM-DD


# ── Helpers ──

def _read_csv_as_dicts(path: Path) -> list[dict]:
    if not path.exists():
        return []
    import csv
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_csv_from_dicts(path: Path, rows: list[dict]):
    if not rows:
        return
    import csv
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


# ── History collapse helpers ─────────────────────────────────────────────
#
# A purely deterministic merge: when the new sync is an N→M quantity change to
# a single item AND the immediately-previous history entry for this workspace
# is also an N→M quantity change to the *same* item, the two are combined
# into one entry. Rapid swipe-to-qty sessions (many ticks per second) thus
# produce one history line instead of dozens, without any fuzzy heuristics:
# the conditions are checked against the structured diff only.
#
# Break conditions (fall through to creating a fresh history entry):
#   • Adds or removes anywhere in the diff (includes qty→0 deletes).
#   • More than one modified item.
#   • Any field other than `quantity` / `shopping_qty` changed.
#   • The two diffs target different items (different `name`).
#   • No previous entry exists, or the previous entry wasn't qty-only.
#
# Special case: if the merged net change is zero (e.g. +1 then −1 back to the
# original qty), the previous entry is removed entirely — the user effectively
# undid their own change.


def _build_sync_placeholder(lang: str, accepted: int) -> str:
    """Localized placeholder shown in history until the LLM summarizer runs."""
    if lang.startswith("zh"):
        return f"手动编辑（{accepted} 项更改）"
    if lang.startswith("ja"):
        return f"手動編集({accepted} 件変更)"
    return f"Manual edit ({accepted} changes)"


def _qty_only_change_signature(diffs: list[dict]) -> tuple[str, str] | None:
    """If `diffs` collectively represents a single-item, quantity-only change,
    return `(item_name, field_name)` identifying the change; else None.

    Qty-only means: exactly one `modified` entry across all diffs, no `added`
    or `removed` entries anywhere, and that entry changed exactly one field
    which must be `quantity` or `shopping_qty`. Zero values on either side
    (was=0 or now=0) disqualify the diff — a 0 transition is a delete or an
    un-delete, not an adjustment, and should stay as its own history record.
    """
    modified_entries: list[dict] = []
    for d in diffs:
        if d.get("added") or d.get("removed"):
            return None
        modified_entries.extend(d.get("modified", []))

    if len(modified_entries) != 1:
        return None

    entry = modified_entries[0]
    changes = entry.get("changes", {})
    if len(changes) != 1:
        return None

    field = next(iter(changes))
    if field not in ("quantity", "shopping_qty"):
        return None

    change = changes[field]
    try:
        was = int(str(change.get("was", "0")).strip() or "0")
        now = int(str(change.get("now", "0")).strip() or "0")
    except (ValueError, TypeError):
        return None
    if was == 0 or now == 0:
        return None  # Delete or restore — not a collapsible adjustment.

    return entry.get("name", ""), field


def _merge_qty_diffs(prev_diffs: list[dict], new_diffs: list[dict]) -> list[dict]:
    """Merge two qty-only diffs referring to the same item/field. Resulting
    diff keeps the OLDEST `was` (from prev) and NEWEST `now` (from new).

    Preconditions (caller enforces): both diffs pass
    `_qty_only_change_signature` and return equal signatures.
    """
    merged = [
        {**d, "modified": [{**m, "changes": {k: dict(v) for k, v in m.get("changes", {}).items()}}
                           for m in d.get("modified", [])]}
        for d in new_diffs
    ]

    # Build a lookup of prev's "was" values by (name, field).
    prev_was: dict[tuple[str, str], str] = {}
    for d in prev_diffs:
        for m in d.get("modified", []):
            for field, change in m.get("changes", {}).items():
                prev_was[(m.get("name", ""), field)] = change.get("was", "")

    # Overwrite each merged entry's "was" with the earlier value.
    for d in merged:
        for m in d.get("modified", []):
            for field, change in m.get("changes", {}).items():
                key = (m.get("name", ""), field)
                if key in prev_was:
                    change["was"] = prev_was[key]
    return merged


def _is_net_zero_qty_diff(diffs: list[dict]) -> bool:
    """True iff every qty change in `diffs` has `was == now` (net-zero)."""
    any_changes = False
    for d in diffs:
        for m in d.get("modified", []):
            for field, change in m.get("changes", {}).items():
                if field not in ("quantity", "shopping_qty"):
                    return False
                any_changes = True
                try:
                    was = int(str(change.get("was", "0")).strip() or "0")
                    now = int(str(change.get("now", "0")).strip() or "0")
                except (ValueError, TypeError):
                    return False
                if was != now:
                    return False
    return any_changes


def _find_previous_workspace_request_dir(workspace_id: str) -> Path | None:
    """Most recent on-disk request directory whose `user` field matches this
    workspace. Iterates in reverse filename order, which (given the
    YYYYMMDD_HHMMSS_ prefix) is reverse-chronological — first match wins.
    """
    if not REQUESTS_DIR.exists():
        return None
    for req_dir in sorted(REQUESTS_DIR.iterdir(), reverse=True):
        if not req_dir.is_dir():
            continue
        meta_path = req_dir / "request.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if meta.get("user") == workspace_id:
            return req_dir
    return None


def _load_previous_diff(req_dir: Path) -> list[dict] | None:
    diff_path = req_dir / "final_diff.json"
    if not diff_path.exists():
        return None
    try:
        data = json.loads(diff_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else None
    except Exception:
        return None


def _update_history_entry_in_place(req_dir: Path, merged_diffs: list[dict],
                                   placeholder: str, now: str,
                                   requested_by_user_id: str):
    """Rewrite an existing history entry's diff/summary files AND its
    in-memory tracker state to reflect a merged diff. Keeps the original
    `created` timestamp so undo ordering stays sensible."""
    request_id = req_dir.name

    (req_dir / "final_diff.json").write_text(
        json.dumps(merged_diffs, ensure_ascii=False, indent=2), encoding="utf-8")

    req_json_path = req_dir / "request.json"
    if req_json_path.exists():
        try:
            meta = json.loads(req_json_path.read_text(encoding="utf-8"))
            meta["request"] = placeholder
            # Preserve original `requested_by` if present; if empty, adopt new.
            if not meta.get("requested_by"):
                meta["requested_by"] = requested_by_user_id
            req_json_path.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[collapse] failed to update request.json: {e}")

    result_json_path = req_dir / "result.json"
    if result_json_path.exists():
        try:
            result = json.loads(result_json_path.read_text(encoding="utf-8"))
            result["diff"] = merged_diffs
            result["message"] = placeholder
            if isinstance(result.get("plan"), dict):
                result["plan"]["intent"] = placeholder
            result_json_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[collapse] failed to update result.json: {e}")

    diff_text = format_diff_text(merged_diffs)
    with _lock:
        entry = _requests.get(request_id)
        if entry is not None:
            entry["summary"] = placeholder
            entry["message"] = placeholder
            entry["request_text"] = placeholder
            entry["diff_text"] = diff_text
            entry["completed_at"] = now
            if isinstance(entry.get("plan"), dict):
                entry["plan"]["intent"] = placeholder


def _delete_history_entry_on_disk(req_dir: Path):
    request_id = req_dir.name
    shutil.rmtree(req_dir, ignore_errors=True)
    with _lock:
        _requests.pop(request_id, None)


def _try_collapse_with_previous(workspace_id: str, new_diffs: list[dict],
                                user_id: str, placeholder: str, now: str) -> bool:
    """Attempt to merge `new_diffs` into the previous qty-only history entry
    for `workspace_id`. Returns True iff the merge occurred (and the caller
    must NOT create a new history entry). Returns False if the new diff
    isn't qty-only OR the previous entry isn't a match — caller proceeds
    with normal history creation.

    Side effects when True:
      • Previous entry's on-disk + in-memory state is rewritten in place.
      • Or, if the merged change nets to zero, the previous entry is deleted.
      • A `request_status_changed` broadcast fires so subscribed clients
        reload history and see the updated / removed entry.
    """
    new_sig = _qty_only_change_signature(new_diffs)
    if new_sig is None:
        return False

    prev_dir = _find_previous_workspace_request_dir(workspace_id)
    if prev_dir is None:
        return False

    prev_diffs = _load_previous_diff(prev_dir)
    if prev_diffs is None:
        return False

    if _qty_only_change_signature(prev_diffs) != new_sig:
        return False

    merged = _merge_qty_diffs(prev_diffs, new_diffs)

    if _is_net_zero_qty_diff(merged):
        request_id = prev_dir.name
        _delete_history_entry_on_disk(prev_dir)
        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status="completed",
                           summary="", message="")
        print(f"[collapse] net-zero — removed entry {request_id}")
        return True

    _update_history_entry_in_place(prev_dir, merged, placeholder, now, user_id)
    _ws_broadcast_sync(workspace_id, "request_status_changed",
                       request_id=prev_dir.name, status="completed",
                       summary=placeholder, message=placeholder)
    print(f"[collapse] merged into {prev_dir.name} ({new_sig[0]}.{new_sig[1]})")
    return True


def _record_sync_history(workspace_id: str, user: dict, accepted: int,
                         description: str, ws_dir: Path,
                         before_items: list, before_shopping: list):
    """Record a manual sync edit as a history entry with diffs for undo support.

    Computes diffs synchronously, saves with a placeholder summary,
    then spawns a background thread to generate an agent-written summary.

    History collapse: if this sync's diff is a pure quantity adjustment to a
    single item AND the immediately previous history entry for this workspace
    is also a pure quantity adjustment to the *same* item, the two are merged
    into one entry instead of creating a new one. This keeps rapid swipe-to-qty
    sessions from spamming history with one record per tick. The rule is
    strictly deterministic — see `_qty_only_change_signature` for the exact
    conditions. Anything that isn't a pure numeric update (rename, unit
    change, delete, add, multi-item edit) breaks the chain and gets its own
    entry, which is what the user wants.
    """
    from app.diff_checker import diff_csv
    import csv as csvmod
    import tempfile

    # Compute diffs first — no history entry to create if nothing changed.
    diffs = []
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir_path = Path(tmpdir)
        for csv_name, before_rows in [("items.csv", before_items), ("shopping.csv", before_shopping)]:
            current_path = ws_dir / csv_name
            if not current_path.exists() or not before_rows:
                continue
            before_path = tmpdir_path / csv_name
            fieldnames = list(before_rows[0].keys())
            with open(before_path, "w", newline="", encoding="utf-8") as f:
                w = csvmod.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                w.writerows(before_rows)
            d = diff_csv(before_path, current_path, ignore_fields={"_version", "updated_at"})
            if d.get("has_changes"):
                diffs.append(d)

    if not diffs:
        return  # No actual changes — skip history entry entirely.

    # Attempt collapse BEFORE allocating a new request_id/dir. If the new
    # change merges into the previous entry, we reuse its ID and files.
    _ws_lang = get_workspace_settings(workspace_id).get("language", "en")
    collapse_placeholder = _build_sync_placeholder(_ws_lang, accepted)
    now = datetime.now().isoformat()

    if _try_collapse_with_previous(
        workspace_id=workspace_id,
        new_diffs=diffs,
        user_id=user.get("user_id", ""),
        placeholder=collapse_placeholder,
        now=now,
    ):
        return  # Merged into previous entry — done.

    # No collapse — proceed with a fresh entry.
    request_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_sync_" + uuid.uuid4().hex[:6]
    req_dir = REQUESTS_DIR / request_id
    req_dir.mkdir(parents=True, exist_ok=True)

    diff_text = format_diff_text(diffs)
    # `collapse_placeholder` and `now` were computed above for the collapse
    # attempt; reuse them so the non-collapsed path renders the same string.
    placeholder = collapse_placeholder

    (req_dir / "final_diff.json").write_text(
        json.dumps(diffs, ensure_ascii=False, indent=2), encoding="utf-8")

    (req_dir / "request.json").write_text(json.dumps({
        "id": request_id,
        "user": workspace_id,
        "request": placeholder,
        "requested_by": user.get("user_id", ""),
        "source": "manual_sync",
        "created": now,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    (req_dir / "result.json").write_text(json.dumps({
        "all_steps_done": True,
        "applied": True,
        "plan": {"type": "manual_sync", "intent": placeholder},
        "diff": diffs,
        "message": placeholder,
        "total_ms": 0,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # Store in in-memory tracker for immediate visibility (placeholder summary)
    with _lock:
        _requests[request_id] = {
            "request_id": request_id,
            "user_id": user.get("user_id", ""),
            "workspace_id": workspace_id,
            "request_text": placeholder,
            "status": "completed",
            "stage": None,
            "applied": True,
            "summary": placeholder,
            "message": placeholder,
            "diff_text": diff_text,
            "plan": {"type": "manual_sync", "intent": placeholder},
            "changed_files": [d["file"] for d in diffs if d.get("has_changes")],
            "timing_ms": 0,
            "created_at": now,
            "completed_at": now,
        }

    # Background: call LLM to generate a clean summary and update records
    # Look up workspace language to produce the summary in user's language
    ws_settings = get_workspace_settings(workspace_id)
    lang_code = ws_settings.get("language", "en")
    lang_name = {"zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese",
                 "ja": "Japanese", "en": "English"}.get(lang_code, "English")

    def _summarize():
        try:
            from app.agent_interface import summarize_sync_changes
            summary = summarize_sync_changes(diff_text, language=lang_name)
            if not summary:
                return

            # Update in-memory entry
            with _lock:
                entry = _requests.get(request_id)
                if entry:
                    entry["summary"] = summary
                    entry["message"] = summary
                    entry["request_text"] = summary
                    entry["plan"]["intent"] = summary

            # Update on-disk files
            req_json_path = req_dir / "request.json"
            if req_json_path.exists():
                meta = json.loads(req_json_path.read_text(encoding="utf-8"))
                meta["request"] = summary
                req_json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

            result_json_path = req_dir / "result.json"
            if result_json_path.exists():
                result = json.loads(result_json_path.read_text(encoding="utf-8"))
                result["message"] = summary
                result["plan"]["intent"] = summary
                result_json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

            # Broadcast so clients reload history and see the localized summary
            _ws_broadcast_sync(workspace_id, "request_status_changed",
                               request_id=request_id, status="completed",
                               summary=summary, message=summary)
            print(f"[sync-history] summarized {request_id}: {summary}")
        except Exception as e:
            print(f"[sync-history] summary failed for {request_id}: {e}")

    threading.Thread(target=_summarize, daemon=True).start()


# Captured at startup — background threads use this to schedule WebSocket broadcasts.
# Kept here as a module-level variable for backwards compatibility, but the
# canonical owner of the loop is `app.notifications` (set via set_event_loop at
# startup). `_ws_broadcast_sync` remains for low-level status-tick broadcasts
# (request stage changes, title summaries) that don't map to a named event type.
_main_event_loop: asyncio.AbstractEventLoop | None = None


def _ws_broadcast_sync(workspace_id: str, msg_type: str, **kwargs):
    """Low-level WS broadcast for per-request status ticks (planning/running/completed).

    For named workspace events (inventory changes, membership changes, etc.)
    call `notify_event(workspace_id, event_type, ...)` instead — it handles
    both WebSocket and push notifications through a single registry.
    """
    loop = _main_event_loop
    if loop is None or loop.is_closed():
        return
    try:
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast(workspace_id, {"type": msg_type, "workspace_id": workspace_id, **kwargs}),
            loop
        )
    except RuntimeError:
        pass  # Event loop shutting down


def _run_agent_task(request_id: str, workspace_id: str, request_text: str, language: str):
    """Background task — runs the full agent workflow. One agent per workspace at a time."""
    ws_agent_lock = _get_workspace_agent_lock(workspace_id)

    ws_agent_lock.acquire()

    with _lock:
        _requests[request_id]["status"] = "running"
        _requests[request_id]["stage"] = "planning"

    # Broadcast status change via WebSocket
    _ws_broadcast_sync(workspace_id, "request_status_changed",
                       request_id=request_id, status="running", stage="planning")

    def on_stage(stage: str):
        with _lock:
            if request_id in _requests:
                _requests[request_id]["stage"] = stage
        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status="running", stage=stage)

    try:
        with _lock:
            requested_by_user_id = _requests.get(request_id, {}).get("user_id")

        result = run_agent(request_text, user_id=workspace_id, language=language,
                           dry_run=False, on_stage=on_stage,
                           requested_by_user_id=requested_by_user_id,
                           request_id=request_id)

        with _lock:
            entry = _requests[request_id]
            entry["completed_at"] = datetime.now().isoformat()

            if result is None:
                entry["status"] = "completed"
                entry["stage"] = None
                entry["applied"] = False
                # Only set summary if not already set by title summarizer
                if not entry.get("summary"):
                    entry["summary"] = "No action needed"
                entry["message"] = "No action needed"
                entry["diff_text"] = ""
                entry["plan"] = None
                entry["changed_files"] = []
                entry["timing_ms"] = 0
            else:
                all_done = result.get("all_steps_done", False)
                entry["status"] = "completed" if all_done else "failed"
                entry["stage"] = None
                entry["applied"] = bool(result.get("applied", False))
                # Only set summary if not already set by title summarizer
                if not entry.get("summary"):
                    entry["summary"] = result.get("plan", {}).get("intent", "")
                entry["message"] = result.get("message", "")
                entry["plan"] = result.get("plan")
                entry["changed_files"] = []
                entry["timing_ms"] = result.get("total_ms", 0)

                diffs = result.get("diff", [])
                entry["diff_text"] = format_diff_text(diffs) if diffs else "No changes."

                for d in diffs:
                    if d.get("has_changes"):
                        entry["changed_files"].append(d.get("file", ""))

        # Broadcast completion + data changed
        status = "completed" if entry.get("status") == "completed" else "failed"
        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status=status,
                           message=entry.get("message", ""),
                           summary=entry.get("summary", ""))
        if status == "completed" and entry.get("applied"):
            notify_event(workspace_id, "inventory_changed",
                         actor_user_id=requested_by_user_id,
                         context={"summary": entry.get("summary", "")})

    except Exception as e:
        with _lock:
            entry = _requests[request_id]
            entry["status"] = "failed"
            entry["stage"] = None
            entry["summary"] = str(e)
            entry["message"] = "Request failed. Please try again."
            print(f"[agent] error for {request_id}:\n{traceback.format_exc()}")
            entry["completed_at"] = datetime.now().isoformat()
        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status="failed",
                           message=str(e))

    finally:
        ws_agent_lock.release()
        with _lock:
            _prune_requests()


def _status_filter(entry: dict) -> dict:
    """Filter internal fields from request entry for API response."""
    exclude = {"user_id", "workspace_id", "request_text", "language"}
    return {k: v for k, v in entry.items() if k not in exclude}


# ── Auth endpoints (no token required) ──

@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/auth/register")
def auth_register(req: AuthRegisterRequest, request: Request):
    """Step 1: Register. Sends verification code to email."""
    _check_rate_limit(request)
    result = user_register(req.email, req.password, req.name)
    if result is None:
        raise HTTPException(409, "Email already registered and verified")
    if isinstance(result, str):
        raise HTTPException(400, result)  # Password validation error
    return result


@app.post("/auth/verify")
def auth_verify(req: AuthVerifyRequest, request: Request):
    """Step 2: Verify email with 6-digit code."""
    _check_rate_limit(request)
    result = verify_email(req.email, req.code)
    if not result:
        raise HTTPException(400, "Invalid or expired verification code")
    return result


@app.post("/auth/resend-code")
def auth_resend_code(req: AuthForgotPasswordRequest, request: Request):
    """Resend verification code."""
    _check_rate_limit(request)
    ok = resend_verification(req.email)
    if not ok:
        raise HTTPException(404, "No pending verification for this email")
    return {"status": "ok", "message": "Verification code resent"}


@app.post("/auth/login")
def auth_login(req: AuthLoginRequest, request: Request):
    """Login with email + password."""
    _check_rate_limit(request)
    result = user_login(req.email, req.password)
    if not result:
        raise HTTPException(401, "Invalid email or password, or account not verified")
    return result


@app.post("/auth/forgot-password")
def auth_forgot_password(req: AuthForgotPasswordRequest, request: Request):
    """Send password reset code to email."""
    _check_rate_limit(request)
    request_password_reset(req.email)
    return {"status": "ok", "message": "If this email is registered, a reset code has been sent"}


@app.post("/auth/reset-password")
def auth_reset_password(req: AuthResetPasswordRequest, request: Request):
    """Reset password with code."""
    _check_rate_limit(request)
    result = reset_password(req.email, req.code, req.new_password)
    if not result:
        raise HTTPException(400, "Invalid or expired reset code")
    return result


@app.get("/auth/me")
def auth_me(user: dict = Depends(get_current_user)):
    """Get current authenticated user info."""
    return user


@app.delete("/auth/account")
def auth_delete_account(user: dict = Depends(get_current_user)):
    """Delete the authenticated user's account and all data. Irreversible."""
    ok = delete_user(user["email"])
    if not ok:
        raise HTTPException(404, "Account not found")
    return {"status": "ok", "message": "Account and all data deleted"}


# ── Push notification device registration ──

class DeviceTokenRequest(BaseModel):
    device_token: str
    platform: str = "ios"


@app.post("/user/device-token")
def register_device_token(req: DeviceTokenRequest, user: dict = Depends(get_current_user)):
    """Register (or refresh) an APNs device token for the current user.

    Clients should call this on every launch and whenever the OS rotates the
    token (AppDelegate didRegisterForRemoteNotifications). Token is unique per
    install — re-registering transfers ownership to the current user (handles
    the case of a shared device switching accounts).
    """
    from app import apns
    token = (req.device_token or "").strip()
    if not token or len(token) < 32:
        raise HTTPException(400, "Invalid device_token")
    apns.register_device(user["user_id"], token, req.platform or "ios")
    return {"status": "ok"}


@app.delete("/user/device-token")
def unregister_device_token(req: DeviceTokenRequest, user: dict = Depends(get_current_user)):
    """Remove a device token (on logout). Only removes if it belongs to caller."""
    from app import apns
    from app.db import get_db
    token = (req.device_token or "").strip()
    if not token:
        return {"status": "ok"}
    # Only delete if token is registered to this user (defensive: another
    # account may have re-registered it, in which case we leave it alone).
    db = get_db()
    db.execute(
        "DELETE FROM user_devices WHERE device_token = ? AND user_id = ?",
        (token, user["user_id"]),
    )
    db.commit()
    return {"status": "ok"}


# ── Per-user notification preferences ──
#
# Single source of truth across all a user's devices. Toggling from one
# device takes effect on every other signed-in device immediately. Server
# checks these flags before APNs fan-out (see `notifications._push_fanout`).

class NotificationPreferences(BaseModel):
    notify_inventory_changes: bool = True


@app.get("/user/notification-preferences", response_model=NotificationPreferences)
def get_notification_preferences(user: dict = Depends(get_current_user)):
    from app.db import get_db
    db = get_db()
    row = db.execute(
        "SELECT notify_inventory_changes FROM users WHERE user_id = ?",
        (user["user_id"],),
    ).fetchone()
    if not row:
        raise HTTPException(404, "User not found")
    return NotificationPreferences(
        notify_inventory_changes=bool(row["notify_inventory_changes"]),
    )


@app.put("/user/notification-preferences", response_model=NotificationPreferences)
def update_notification_preferences(prefs: NotificationPreferences,
                                    user: dict = Depends(get_current_user)):
    from app.db import get_db
    db = get_db()
    db.execute(
        "UPDATE users SET notify_inventory_changes = ? WHERE user_id = ?",
        (1 if prefs.notify_inventory_changes else 0, user["user_id"]),
    )
    db.commit()
    return prefs


# ── Workspace endpoints ──

class CreateWorkspaceRequest(BaseModel):
    name: str = "Home"


class RenameWorkspaceRequest(BaseModel):
    name: str


class InviteRequest(BaseModel):
    method: str = "qr"  # "qr" or "email"
    email: str = ""  # required if method="email"


class JoinRequest(BaseModel):
    code: str


class RemoveMemberRequest(BaseModel):
    user_id: str


@app.post("/workspaces")
def api_create_workspace(req: CreateWorkspaceRequest, user: dict = Depends(get_current_user)):
    """Create a new workspace. Caller becomes owner."""
    return create_workspace(req.name, user["user_id"])


@app.get("/workspaces")
def api_list_workspaces(user: dict = Depends(get_current_user)):
    """List all workspaces the user is a member of."""
    return list_user_workspaces(user["user_id"])


@app.patch("/workspaces/{workspace_id}")
def api_rename_workspace(workspace_id: str, req: RenameWorkspaceRequest,
                         user: dict = Depends(get_current_user)):
    """Rename a workspace (owner only)."""
    if not rename_workspace(workspace_id, req.name, user["user_id"]):
        raise HTTPException(403, "Not allowed or workspace not found")
    notify_event(workspace_id, "workspace_settings_changed",
                 actor_user_id=user["user_id"])
    return {"status": "ok"}


@app.get("/workspaces/{workspace_id}/settings")
def api_get_workspace_settings(workspace_id: str, user: dict = Depends(get_current_user)):
    """Get workspace settings."""
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")
    return get_workspace_settings(workspace_id)


@app.put("/workspaces/{workspace_id}/settings")
def api_update_workspace_settings(workspace_id: str, settings: dict,
                                  user: dict = Depends(get_current_user)):
    """Update workspace settings (owner only)."""
    if not update_workspace_settings(workspace_id, settings, user["user_id"]):
        raise HTTPException(403, "Not allowed or workspace not found")
    notify_event(workspace_id, "workspace_settings_changed",
                 actor_user_id=user["user_id"])
    return {"status": "ok"}


class TranslateRequest(BaseModel):
    target_language: str


@app.post("/workspaces/{workspace_id}/translate")
def api_translate_workspace(workspace_id: str, req: TranslateRequest,
                            background_tasks: BackgroundTasks,
                            user: dict = Depends(get_current_user)):
    """Translate all inventory + shopping data to target language.

    Runs as a background task so the endpoint returns immediately.
    Creates a history entry with diff so translation is undoable.
    """
    _validate_id(workspace_id, "workspace_id")
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission")

    target_language = (req.target_language or "").strip()
    if not target_language:
        raise HTTPException(400, "target_language required")

    # Create an immediate request entry so UI shows "running"
    request_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_translate_" + uuid.uuid4().hex[:6]
    now = datetime.now().isoformat()
    placeholder = f"Translating to {target_language}..."

    with _lock:
        _requests[request_id] = {
            "request_id": request_id,
            "user_id": user["user_id"],
            "workspace_id": workspace_id,
            "request_text": placeholder,
            "status": "running",
            "stage": "translating",
            "applied": False,
            "summary": placeholder,
            "message": "",
            "created_at": now,
            "completed_at": None,
        }

    _ws_broadcast_sync(workspace_id, "request_status_changed",
                       request_id=request_id, status="running", stage="translating")

    background_tasks.add_task(_run_translate_task, request_id, workspace_id, target_language, user["user_id"])
    return {"status": "queued", "request_id": request_id}


def _run_translate_task(request_id: str, workspace_id: str, target_language: str, user_id: str):
    """Background task: translate CSVs via LLM, apply, create history entry."""
    from app.main import WorkspaceLock
    from app.diff_checker import read_csv_rows, diff_csv
    from app.agent_interface import translate_workspace_csvs
    from app.snapshot_manager import _resolve_workspace_dir
    import csv as csvmod
    import tempfile

    try:
        ws_dir = get_workspace_dir(workspace_id)
        items_path = ws_dir / "items.csv"
        shopping_path = ws_dir / "shopping.csv"

        # Read current state
        items_csv = items_path.read_text(encoding="utf-8") if items_path.exists() else ""
        shopping_csv = shopping_path.read_text(encoding="utf-8") if shopping_path.exists() else ""

        # Call LLM
        result = translate_workspace_csvs(items_csv, shopping_csv, target_language)
        if not result:
            raise RuntimeError("Translation failed")
        new_items, new_shopping = result

        # Create request directory for history
        req_dir = REQUESTS_DIR / request_id
        req_dir.mkdir(parents=True, exist_ok=True)
        (req_dir / "request.json").write_text(json.dumps({
            "id": request_id,
            "user": workspace_id,
            "request": f"Translate to {target_language}",
            "requested_by": user_id,
            "source": "translate",
            "created": datetime.now().isoformat(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        # Apply under workspace lock, then compute diff
        with WorkspaceLock(ws_dir):
            # Snapshot before-state to temp for diffing
            with tempfile.TemporaryDirectory() as tmpdir:
                tmpdir_path = Path(tmpdir)
                (tmpdir_path / "items.csv").write_text(items_csv, encoding="utf-8")
                (tmpdir_path / "shopping.csv").write_text(shopping_csv, encoding="utf-8")

                # Write translated CSVs
                if new_items.strip():
                    items_path.write_text(new_items + ("\n" if not new_items.endswith("\n") else ""),
                                          encoding="utf-8")
                if new_shopping.strip():
                    shopping_path.write_text(new_shopping + ("\n" if not new_shopping.endswith("\n") else ""),
                                             encoding="utf-8")

                # Compute diff for undo support
                diffs = []
                for csv_name in ("items.csv", "shopping.csv"):
                    before_path = tmpdir_path / csv_name
                    after_path = ws_dir / csv_name
                    if before_path.exists() and after_path.exists():
                        d = diff_csv(before_path, after_path,
                                     ignore_fields={"_version", "updated_at"})
                        if d.get("has_changes"):
                            diffs.append(d)

            from app.csv_metadata import write_metadata_files
            write_metadata_files(ws_dir)

        # Save diff for undo
        (req_dir / "final_diff.json").write_text(
            json.dumps(diffs, ensure_ascii=False, indent=2), encoding="utf-8")

        summary = f"Translated to {target_language}"
        (req_dir / "result.json").write_text(json.dumps({
            "all_steps_done": True,
            "applied": bool(diffs),
            "plan": {"type": "translate", "intent": summary},
            "diff": diffs,
            "message": summary,
            "total_ms": 0,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

        # Update in-memory
        with _lock:
            entry = _requests.get(request_id, {})
            entry.update({
                "status": "completed",
                "stage": None,
                "applied": bool(diffs),
                "summary": summary,
                "message": summary,
                "diff_text": format_diff_text(diffs),
                "completed_at": datetime.now().isoformat(),
            })
            _requests[request_id] = entry

        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status="completed",
                           summary=summary, message=summary)
        notify_event(workspace_id, "inventory_changed",
                     actor_user_id=user_id,
                     context={"summary": summary})
        print(f"[translate] {request_id} completed: {summary}")

    except Exception as e:
        print(f"[translate] {request_id} failed: {e}")
        with _lock:
            entry = _requests.get(request_id, {})
            entry.update({
                "status": "failed",
                "stage": None,
                "summary": "Translation failed",
                "message": "Translation failed. Please try again.",
                "completed_at": datetime.now().isoformat(),
            })
            _requests[request_id] = entry
        _ws_broadcast_sync(workspace_id, "request_status_changed",
                           request_id=request_id, status="failed",
                           message="Translation failed")


@app.delete("/workspaces/{workspace_id}")
def api_delete_workspace(workspace_id: str, user: dict = Depends(get_current_user)):
    """Delete a workspace and all data (owner only)."""
    if not delete_workspace(workspace_id, user["user_id"]):
        raise HTTPException(403, "Not allowed or workspace not found")
    return {"status": "ok"}


@app.post("/workspaces/{workspace_id}/leave")
def api_leave_workspace(workspace_id: str, user: dict = Depends(get_current_user)):
    """Leave a workspace (non-owners only)."""
    if not leave_workspace(workspace_id, user["user_id"]):
        raise HTTPException(400, "Cannot leave (are you the owner?)")
    notify_event(workspace_id, "member_left", actor_user_id=user["user_id"])
    return {"status": "ok"}


@app.get("/workspaces/{workspace_id}/members")
def api_get_members(workspace_id: str, user: dict = Depends(get_current_user)):
    """List workspace members."""
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")
    members = get_members(workspace_id)
    if members is None:
        raise HTTPException(404, "Workspace not found")
    return members


@app.delete("/workspaces/{workspace_id}/members/{target_user_id}")
def api_remove_member(workspace_id: str, target_user_id: str,
                      user: dict = Depends(get_current_user)):
    """Remove a member from workspace (owner only)."""
    if not remove_member(workspace_id, target_user_id, user["user_id"]):
        raise HTTPException(403, "Not allowed")
    notify_event(workspace_id, "member_removed", actor_user_id=user["user_id"])
    return {"status": "ok"}


@app.post("/workspaces/{workspace_id}/invite")
def api_create_invite(workspace_id: str, req: InviteRequest,
                      user: dict = Depends(get_current_user)):
    """Generate an invite code (owner only). method='qr' (1-min) or 'email' (no expiry)."""
    result = create_invite(workspace_id, user["user_id"], req.method)
    if not result:
        raise HTTPException(403, "Not allowed or workspace not found")

    # If email method, send invite email
    if req.method == "email" and req.email:
        from app.user_store import _send_email
        invite_url = f"https://api.greybay.org/invite/{result['code']}"
        _send_email(
            to=req.email,
            subject=f"Butler — You're invited to '{result['workspace_name']}'",
            html=f"""<p>You've been invited to join <strong>{result['workspace_name']}</strong> on Butler.</p>
<p><a href="{invite_url}" style="display:inline-block;padding:12px 24px;background:#4A90D9;color:white;border-radius:8px;text-decoration:none;font-weight:600;">Accept Invite</a></p>
<p style="color:#888;font-size:13px;">Or open this link: {invite_url}</p>""",
            plain=f"You're invited to join '{result['workspace_name']}' on Butler.\n\nAccept: {invite_url}",
        )

    return result


@app.post("/workspaces/join")
def api_join_workspace(req: JoinRequest, user: dict = Depends(get_current_user)):
    """Join a workspace via invite code."""
    result = accept_invite(req.code, user["user_id"])
    if not result:
        raise HTTPException(400, "Invalid or expired invite code")
    notify_event(result.get("workspace_id", ""), "member_joined",
                 actor_user_id=user["user_id"])
    return result


# Invite link handler (no auth — opens web page for unauthenticated users)
from fastapi.responses import HTMLResponse

@app.get("/invite/{code}", response_class=HTMLResponse)
def invite_landing_page(code: str):
    """Web page for invite links. Tells user to open the app."""
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Butler Invite</title>
<style>body{{font-family:-apple-system,sans-serif;text-align:center;padding:60px 24px;color:#333;}}
.code{{background:#f0f4f8;padding:16px;border-radius:12px;font-family:monospace;font-size:18px;margin:24px auto;max-width:300px;word-break:break-all;}}
.btn{{display:inline-block;padding:14px 28px;background:#4A90D9;color:white;border-radius:12px;text-decoration:none;font-weight:600;margin-top:16px;}}
</style></head>
<body>
<div style="font-size:48px;margin-bottom:16px;">📦</div>
<h1>Butler Invite</h1>
<p>You've been invited to a shared workspace.</p>
<p>Open the Butler app and tap <strong>+</strong> → <strong>Join with Code</strong></p>
<div class="code">{code}</div>
<p style="color:#888;font-size:13px;">Or scan the QR code if you have one.</p>
</body></html>"""


# ── Request endpoints (token required, scoped to workspace) ──

@app.post("/request", response_model=RequestStatus)
def submit_request(req: AgentRequest, background_tasks: BackgroundTasks,
                   user: dict = Depends(get_current_user)):
    """Submit a text request to a workspace."""
    workspace_id = req.workspace_id
    if not workspace_id or not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission for this workspace")
    ws_dir = get_workspace_dir(workspace_id)
    if not ws_dir.exists():
        raise HTTPException(404, "Workspace not found")

    request_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    now = datetime.now().isoformat()

    entry = {
        "request_id": request_id,
        "user_id": user["user_id"],
        "workspace_id": workspace_id,
        "request_text": req.request_text,
        "language": req.language,
        "status": "queued",
        "stage": None,
        "summary": None,
        "message": None,
        "diff_text": None,
        "plan": None,
        "changed_files": None,
        "timing_ms": None,
        "created_at": now,
        "completed_at": None,
    }

    with _lock:
        _requests[request_id] = entry

    background_tasks.add_task(_run_agent_task, request_id, workspace_id,
                              req.request_text, req.language)

    # Parallel: generate concise title in workspace language (same path as voice requests)
    ws_settings = get_workspace_settings(workspace_id)
    lang_code = ws_settings.get("language", req.language or "en")
    lang_name = {"zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese",
                 "ja": "Japanese", "en": "English"}.get(lang_code, "English")

    def _summarize_text_title():
        try:
            from app.agent_interface import summarize_request_title
            # For text requests we only have one "transcription" — pass it as both
            # apple_text and whisper_text so the prompt sees consistent input.
            title = summarize_request_title(req.request_text, req.request_text, lang_name)
            if title:
                with _lock:
                    if request_id in _requests:
                        _requests[request_id]["summary"] = title
                _ws_broadcast_sync(workspace_id, "request_status_changed",
                                   request_id=request_id, status="running",
                                   summary=title, message="")
                print(f"[title-text] {request_id}: {title}")
        except Exception as e:
            print(f"[title-text] failed: {e}")
    threading.Thread(target=_summarize_text_title, daemon=True).start()

    return RequestStatus(**_status_filter(entry))


@app.post("/request/voice", response_model=RequestStatus)
async def submit_voice_request(
    audio: UploadFile = File(...),
    workspace_id: str = Form(""),
    language: str = Form("zh-Hans"),
    apple_transcript: str = Form(""),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    user: dict = Depends(get_current_user),
):
    """Submit a voice request to a workspace."""
    user_id = user["user_id"]
    if not workspace_id or not check_permission(workspace_id, user_id, "edit"):
        raise HTTPException(403, "No edit permission for this workspace")
    ws_dir = get_workspace_dir(workspace_id)
    if not ws_dir.exists():
        raise HTTPException(404, "Workspace not found")

    # Read audio
    audio_bytes = await audio.read()
    if len(audio_bytes) < 1000:
        raise HTTPException(400, "Audio file too small")
    if len(audio_bytes) > 10 * 1024 * 1024:
        raise HTTPException(413, "Audio file too large (max 10MB)")

    # Transcribe
    try:
        # Map language code to Whisper language hint
        # Let Whisper auto-detect language — users may speak in any language
        request_text = whisper_transcribe(audio_bytes, filename=audio.filename or "recording.m4a",
                                          language=None)
    except ValueError as e:
        raise HTTPException(422, str(e))  # "too short or unclear"
    except RuntimeError as e:
        raise HTTPException(502, f"Transcription failed: {e}")

    # Create request entry (same as text endpoint)
    request_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    now = datetime.now().isoformat()

    entry = {
        "request_id": request_id,
        "user_id": user_id,
        "workspace_id": workspace_id,
        "request_text": request_text,
        "language": language,
        "status": "queued",
        "stage": None,
        "summary": None,
        "message": None,
        "diff_text": None,
        "plan": None,
        "changed_files": None,
        "timing_ms": None,
        "created_at": now,
        "completed_at": None,
    }

    with _lock:
        _requests[request_id] = entry

    background_tasks.add_task(_run_agent_task, request_id, workspace_id,
                              request_text, language)

    # Parallel: generate concise title from transcriptions (doesn't block response)
    ws_settings = get_workspace_settings(workspace_id)
    lang_code = ws_settings.get("language", language or "en")
    lang_name = {"zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese",
                 "ja": "Japanese", "en": "English"}.get(lang_code, "English")

    def _summarize_title():
        try:
            from app.agent_interface import summarize_request_title
            title = summarize_request_title(request_text, apple_transcript or "", lang_name)
            if title:
                with _lock:
                    if request_id in _requests:
                        _requests[request_id]["summary"] = title
                # Broadcast the updated title so clients reload history
                _ws_broadcast_sync(workspace_id, "request_status_changed",
                                   request_id=request_id, status="running",
                                   summary=title, message="")
                print(f"[title] {request_id}: {title}")
        except Exception as e:
            print(f"[title] failed: {e}")
    threading.Thread(target=_summarize_title, daemon=True).start()

    # Return status with transcribed text in summary so app can show it
    entry["summary"] = request_text
    return RequestStatus(**_status_filter(entry))


@app.get("/request/{request_id}", response_model=RequestStatus)
def get_request_status(request_id: str, user: dict = Depends(get_current_user)):
    """Poll the status of a submitted request."""
    with _lock:
        entry = _requests.get(request_id)
    if not entry:
        raise HTTPException(404, "Request not found")
    # Check: user must be a member of the workspace this request belongs to
    ws_id = entry.get("workspace_id") or entry.get("user_id", "")
    if ws_id and ws_id.startswith("ws_") and not check_permission(ws_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member of this workspace")
    return RequestStatus(**_status_filter(entry))


@app.get("/workspaces/{workspace_id}/history")
def list_workspace_history(workspace_id: str, limit: int = 50,
                           user: dict = Depends(get_current_user)):
    """List all requests for a workspace (from all users). Includes on-disk + in-memory.

    Each entry carries `requested_by` (user_id) and `requested_by_name`
    (display name, or email local-part fallback) so the history detail page
    can show *who* made each change in a shared workspace.
    """
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")

    entries = []

    # In-memory (active/recent). Note: `user_id` here is the *author*, not the
    # workspace — we treat it as requested_by for display purposes.
    with _lock:
        for e in _requests.values():
            if e.get("workspace_id") == workspace_id or e.get("user_id") == workspace_id:
                copy = {k: v for k, v in e.items() if k != "language"}
                # In-memory requests store the author in user_id; copy it across.
                if copy.get("workspace_id") == workspace_id and not copy.get("requested_by"):
                    copy["requested_by"] = copy.get("user_id", "")
                entries.append(copy)

    # On-disk (completed, persisted)
    seen_ids = {e.get("request_id") for e in entries}
    if REQUESTS_DIR.exists():
        for req_dir in sorted(REQUESTS_DIR.iterdir(), reverse=True):
            if len(entries) >= limit:
                break
            result_path = req_dir / "result.json"
            request_path = req_dir / "request.json"
            if not request_path.exists():
                continue
            try:
                meta = json.loads(request_path.read_text(encoding="utf-8"))
                if meta.get("user") != workspace_id:
                    continue
                rid = meta.get("id", req_dir.name)
                if rid in seen_ids:
                    continue

                entry = {
                    "request_id": rid,
                    "user_id": workspace_id,
                    "request_text": meta.get("request", ""),
                    "requested_by": meta.get("requested_by", ""),
                    "created_at": meta.get("created", ""),
                }

                if result_path.exists():
                    result = json.loads(result_path.read_text(encoding="utf-8"))
                    entry["status"] = "completed" if result.get("all_steps_done") else "failed"
                    entry["applied"] = bool(result.get("applied", False))
                    entry["undone"] = bool(meta.get("undone", False))
                    entry["message"] = result.get("message", "")
                    entry["summary"] = result.get("plan", {}).get("intent", "")
                    entry["diff_text"] = format_diff_text(result.get("diff", []))
                    entry["timing_ms"] = result.get("total_ms", 0)
                    entry["completed_at"] = entry["created_at"]  # Approximate
                else:
                    # No result.json — either still running (should be in-memory)
                    # or was interrupted. Skip if no result available.
                    entry["status"] = "failed"
                    entry["message"] = "Interrupted or incomplete"
                    entry["applied"] = False

                entries.append(entry)
            except (json.JSONDecodeError, Exception):
                continue

    entries.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    entries = entries[:limit]

    # Batch-resolve author display names for the entries we're about to return.
    # Single SQL lookup per unique user_id — avoids N+1 on large histories.
    unique_authors = {e.get("requested_by") for e in entries if e.get("requested_by")}
    if unique_authors:
        from app.db import get_db
        db = get_db()
        placeholders = ",".join("?" * len(unique_authors))
        rows = db.execute(
            f"SELECT user_id, name, email FROM users WHERE user_id IN ({placeholders})",
            list(unique_authors),
        ).fetchall()
        name_by_id = {}
        for r in rows:
            display = (r["name"] or "").strip()
            if not display:
                display = (r["email"] or "").split("@")[0]
            name_by_id[r["user_id"]] = display
        for e in entries:
            uid = e.get("requested_by")
            if uid:
                e["requested_by_name"] = name_by_id.get(uid, "")

    return entries


@app.delete("/workspaces/{workspace_id}/history/{request_id}")
def delete_history_entry(workspace_id: str, request_id: str,
                         user: dict = Depends(get_current_user)):
    """Delete a single history entry. Any member with edit permission can delete.

    Note: this only removes the history record; it does NOT undo the changes.
    Use /undo if you want to reverse the actions.
    """
    _validate_id(workspace_id, "workspace_id")
    _validate_id(request_id, "request_id")
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission")

    # Remove from in-memory tracker
    with _lock:
        if request_id in _requests:
            entry = _requests[request_id]
            entry_ws = entry.get("workspace_id") or entry.get("user_id", "")
            if entry_ws == workspace_id:
                del _requests[request_id]

    # Remove from disk
    req_dir = REQUESTS_DIR / request_id
    if req_dir.exists():
        try:
            meta_path = req_dir / "request.json"
            if meta_path.exists():
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("user") == workspace_id:
                    shutil.rmtree(req_dir, ignore_errors=True)
        except Exception as e:
            print(f"[history] delete error: {e}")

    return {"status": "ok"}


@app.delete("/workspaces/{workspace_id}/history")
def clear_workspace_history(workspace_id: str, user: dict = Depends(get_current_user)):
    """Clear all history for a workspace. Owner only."""
    role = get_user_role(workspace_id, user["user_id"])
    if role != "owner":
        raise HTTPException(403, "Only workspace owner can clear history")

    removed = 0

    # Clear in-memory entries for this workspace
    with _lock:
        to_remove = [rid for rid, e in _requests.items()
                     if e.get("workspace_id") == workspace_id or e.get("user_id") == workspace_id]
        for rid in to_remove:
            del _requests[rid]
            removed += 1

    # Clear on-disk request directories for this workspace
    if REQUESTS_DIR.exists():
        for req_dir in REQUESTS_DIR.iterdir():
            request_path = req_dir / "request.json"
            if not request_path.exists():
                continue
            try:
                meta = json.loads(request_path.read_text(encoding="utf-8"))
                if meta.get("user") == workspace_id:
                    shutil.rmtree(req_dir, ignore_errors=True)
                    removed += 1
            except (json.JSONDecodeError, Exception):
                continue

    return {"status": "ok", "removed": removed}


# Keep legacy endpoint for backward compatibility
@app.get("/requests")
def list_requests(limit: int = 20, user: dict = Depends(get_current_user)):
    """Legacy — list recent requests from in-memory tracker."""
    with _lock:
        all_entries = [
            {k: v for k, v in e.items() if k != "language"}
            for e in _requests.values()
        ]
    all_entries.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return all_entries[:limit]


@app.post("/request/{request_id}/undo")
def undo_request_endpoint(request_id: str, user: dict = Depends(get_current_user)):
    """Undo a completed request. Nuclear overwrite."""
    _validate_id(request_id, "request_id")
    req_dir = REQUESTS_DIR / request_id
    req_json = req_dir / "request.json"
    if not req_json.exists():
        raise HTTPException(404, "Request not found")
    try:
        req_meta = json.loads(req_json.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise HTTPException(500, "Corrupted request metadata")

    workspace_id = str(req_meta.get("user", "")).strip()
    if not workspace_id:
        raise HTTPException(500, "Missing workspace in request metadata")
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission for this workspace")

    role = get_user_role(workspace_id, user["user_id"])
    if not role:
        raise HTTPException(403, "Not a member")

    requester_id = user["user_id"]
    is_owner = role == "owner"

    # Persisted creator for durable policy (survives restarts). Fallback to in-memory tracker.
    request_creator = str(req_meta.get("requested_by", "")).strip()
    if not request_creator:
        with _lock:
            request_creator = str(_requests.get(request_id, {}).get("user_id", "")).strip()

    if not is_owner and request_creator != requester_id:
        joined_at_raw = get_member_joined_at(workspace_id, requester_id)
        request_created_raw = str(req_meta.get("created", "")).strip()

        if not joined_at_raw or not request_created_raw:
            raise HTTPException(403, "Only workspace owner can undo this legacy request")

        def _parse_iso(ts: str) -> datetime | None:
            try:
                dt = datetime.fromisoformat(ts)
            except ValueError:
                if ts.endswith("Z"):
                    try:
                        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    except ValueError:
                        return None
                else:
                    return None
            if dt.tzinfo is not None:
                return dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt

        joined_at = _parse_iso(joined_at_raw)
        request_created = _parse_iso(request_created_raw)
        if not joined_at or not request_created:
            raise HTTPException(403, "Only workspace owner can undo this legacy request")
        if request_created < joined_at:
            raise HTTPException(403, "Cannot undo requests created before you joined this workspace")

    ok = undo_request(request_id)
    if not ok:
        raise HTTPException(404, "Request not found or no pre-snapshot available")
    notify_event(workspace_id, "inventory_changed",
                 actor_user_id=user["user_id"],
                 ws_payload={"changed_by": "undo"})
    return {"status": "ok", "request_id": request_id}


@app.post("/request/{request_id}/redo")
def redo_request_endpoint(request_id: str, user: dict = Depends(get_current_user)):
    """Redo a previously undone request."""
    _validate_id(request_id, "request_id")
    req_dir = REQUESTS_DIR / request_id
    req_json = req_dir / "request.json"
    if not req_json.exists():
        raise HTTPException(404, "Request not found")
    try:
        req_meta = json.loads(req_json.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise HTTPException(500, "Corrupted request metadata")

    workspace_id = str(req_meta.get("user", "")).strip()
    if not workspace_id:
        raise HTTPException(500, "Missing workspace in request metadata")
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission for this workspace")

    ok = redo_request(request_id)
    if not ok:
        raise HTTPException(404, "Request not found, not undone, or no diff available")
    notify_event(workspace_id, "inventory_changed",
                 actor_user_id=user["user_id"],
                 ws_payload={"changed_by": "redo"})
    return {"status": "ok", "request_id": request_id}


# ── Workspace data endpoints (token required, scoped to workspace_id) ──

@app.get("/workspaces/{workspace_id}/data")
def api_get_workspace_data(workspace_id: str, user: dict = Depends(get_current_user)):
    """Get workspace CSV data (items + shopping)."""
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")
    ws_dir = get_workspace_dir(workspace_id)
    if not ws_dir.exists():
        raise HTTPException(404, "Workspace not found")
    return {
        "workspace_id": workspace_id,
        "items": _read_csv_as_dicts(ws_dir / "items.csv"),
        "shopping": _read_csv_as_dicts(ws_dir / "shopping.csv"),
    }


@app.post("/workspaces/{workspace_id}/sync")
def api_sync_workspace_data(workspace_id: str, data: WorkspaceData,
                            user: dict = Depends(get_current_user)):
    """Upload workspace data. Version-based conflict detection per row.

    For each item/shopping row:
    - Client sends _version it read. Server compares with current _version.
    - Same version → client change accepted, version incremented.
    - Client version < server version → CONFLICT. Server keeps its version.
      Client's change is logged to conflict_log.jsonl for user review.
    - New item (not on server) → accepted, version set to 1.

    Shopping soft-delete semantics:
    - "remove from shopping" means shopping_qty = 0 (row retained).
    - Missing shopping rows in client payload are preserved (no implicit delete by omission).
    """
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission")
    ws_dir = get_workspace_dir(workspace_id)
    ws_dir.mkdir(parents=True, exist_ok=True)

    from app.main import WorkspaceLock
    from app.diff_checker import read_csv_rows
    import csv as csvmod

    accepted = 0
    conflicts = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _parse_version(raw: str | int | None) -> int:
        try:
            return int(raw or 0)
        except (TypeError, ValueError):
            return 0

    def _collect_fieldnames(rows: list[dict], preferred: list[str]) -> list[str]:
        """Stable union of known columns + any extras present in rows."""
        seen = set()
        out: list[str] = []
        for k in preferred:
            if k not in seen:
                out.append(k)
                seen.add(k)
        for row in rows:
            for k in row.keys():
                if k not in seen:
                    out.append(k)
                    seen.add(k)
        return out

    def _merge_table(
        server_rows: list[dict],
        incoming_rows: list[dict],
        table_label: str,
    ) -> tuple[list[dict], int]:
        """Merge client-sent rows into the server state using row_id as the
        primary key (with name as a legacy fallback).

        This is what makes renames work: a client that changes `name` while
        keeping `row_id` matches the existing server row by ID and updates
        it in place — instead of the old name-keyed logic, which created a
        brand-new server row every time a name was edited.

        Returns (merged_rows, accepted_count). Conflicts are appended to the
        outer `conflicts` list.
        """
        nonlocal accepted

        # Copy server rows so we can mutate freely without corrupting input.
        merged = [dict(r) for r in server_rows]

        # Lookup indices → point at positions in `merged`. Rows can have
        # either a row_id, a name, or both; we index by whichever we have so
        # incoming rows can match via either route.
        by_id: dict[str, int] = {}
        by_name: dict[str, int] = {}
        for i, r in enumerate(merged):
            rid = (r.get("row_id") or "").strip()
            nm = (r.get("name") or "").strip()
            if rid:
                by_id[rid] = i
            if nm and nm not in by_name:
                by_name[nm] = i

        local_accepted = 0

        for incoming in incoming_rows:
            inc_name = (incoming.get("name") or "").strip()
            if not inc_name:
                continue  # Rows without a name are meaningless — skip.
            inc_rid = (incoming.get("row_id") or "").strip()

            # Match: row_id wins. If that misses (or client omitted id),
            # fall back to name for legacy compatibility.
            idx: int | None = None
            matched_by_id = False
            if inc_rid:
                idx = by_id.get(inc_rid)
                matched_by_id = idx is not None
            if idx is None:
                idx = by_name.get(inc_name)

            if idx is None:
                # Net-new row. Assign a row_id server-side if the client
                # didn't provide one so future clients can match by ID.
                new_row = dict(incoming)
                if not (new_row.get("row_id") or "").strip():
                    new_row["row_id"] = uuid.uuid4().hex
                new_row["_version"] = "1"
                new_row["updated_at"] = now
                merged.append(new_row)
                new_idx = len(merged) - 1
                by_id[new_row["row_id"]] = new_idx
                by_name[inc_name] = new_idx
                local_accepted += 1
                continue

            server_row = merged[idx]
            client_ver = _parse_version(incoming.get("_version", "0"))
            server_ver = _parse_version(server_row.get("_version", "0"))

            if client_ver < server_ver:
                # Stale write — server's version is newer. Log the conflict
                # and leave the server row as-is.
                conflicts.append({
                    "table": table_label,
                    "item": inc_name,
                    "client_version": client_ver,
                    "server_version": server_ver,
                    "client_wanted": {k: v for k, v in incoming.items() if k not in ("_version", "updated_at")},
                    "server_kept": {k: v for k, v in server_row.items() if k not in ("_version", "updated_at")},
                })
                continue

            # Fresh write (client_ver >= server_ver). Check whether anything
            # actually changed — ignoring the bookkeeping fields — before
            # bumping the version, otherwise every sync creates a new revision.
            def _data_fields(row: dict) -> dict:
                return {k: v for k, v in row.items() if k not in ("_version", "updated_at")}

            inc_fields = _data_fields(incoming)
            srv_fields = _data_fields(server_row)

            # Backfill row_id on the server row if we matched by name and the
            # server didn't yet have one — lets the next rename match by ID.
            if not matched_by_id and inc_rid and not (server_row.get("row_id") or "").strip():
                server_row["row_id"] = inc_rid
                by_id[inc_rid] = idx
                srv_fields = _data_fields(server_row)

            if inc_fields == srv_fields:
                # No-op write — don't churn versions or generate history noise.
                continue

            new_row = dict(incoming)
            # Preserve row_id — the merge must never forget it, even if the
            # client somehow sends an empty one.
            new_row["row_id"] = server_row.get("row_id") or inc_rid or uuid.uuid4().hex
            new_row["_version"] = str(server_ver + 1)
            new_row["updated_at"] = now

            # If the name changed, update the by_name index so subsequent
            # rows in the same batch see the new name.
            old_name = (server_row.get("name") or "").strip()
            new_name = (new_row.get("name") or "").strip()
            if old_name and old_name != new_name and by_name.get(old_name) == idx:
                del by_name[old_name]
            if new_name:
                by_name[new_name] = idx
            by_id[new_row["row_id"]] = idx

            merged[idx] = new_row
            local_accepted += 1

        accepted += local_accepted
        return merged, local_accepted

    with WorkspaceLock(ws_dir):
        # Capture before-state inside lock to avoid race conditions
        _before_items = read_csv_rows(ws_dir / "items.csv") if (ws_dir / "items.csv").exists() else []
        _before_shopping = read_csv_rows(ws_dir / "shopping.csv") if (ws_dir / "shopping.csv").exists() else []

        if data.items:
            server_path = ws_dir / "items.csv"
            server_rows = read_csv_rows(server_path) if server_path.exists() else []
            merged_rows, _ = _merge_table(server_rows, data.items, "items")
            if merged_rows:
                fieldnames = _collect_fieldnames(
                    merged_rows,
                    ["row_id", "name", "quantity", "unit", "location", "expiry_date",
                     "low_stock_threshold", "category", "tags", "updated_at",
                     "notes", "_version"],
                )
                with open(server_path, "w", newline="", encoding="utf-8") as f:
                    w = csvmod.DictWriter(f, fieldnames=fieldnames)
                    w.writeheader()
                    w.writerows(merged_rows)

        # Shopping: same row_id-keyed merge. Missing rows in client payload
        # are preserved (no implicit deletions by omission).
        if data.shopping is not None:
            server_path = ws_dir / "shopping.csv"
            server_rows = read_csv_rows(server_path) if server_path.exists() else []
            merged_rows, _ = _merge_table(server_rows, data.shopping, "shopping")
            if merged_rows:
                fieldnames = _collect_fieldnames(
                    merged_rows,
                    ["row_id", "name", "shopping_qty", "unit", "updated_at", "_version"],
                )
                with open(server_path, "w", newline="", encoding="utf-8") as f:
                    w = csvmod.DictWriter(f, fieldnames=fieldnames)
                    w.writeheader()
                    w.writerows(merged_rows)
            else:
                # Keep file present with headers after full clear.
                with open(server_path, "w", newline="", encoding="utf-8") as f:
                    w = csvmod.DictWriter(f, fieldnames=["row_id", "name", "shopping_qty", "unit", "updated_at", "_version"])
                    w.writeheader()

    # Log conflicts to workspace conflict log
    if conflicts:
        conflict_log_path = ws_dir / "conflict_log.jsonl"
        with open(conflict_log_path, "a", encoding="utf-8") as f:
            for c in conflicts:
                entry = {
                    "timestamp": now,
                    "user_id": user["user_id"],
                    "user_email": user.get("email", ""),
                    **c,
                }
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    from app.csv_metadata import write_metadata_files
    write_metadata_files(ws_dir)

    # Record manual edit as history entry (if actual changes were made)
    if accepted > 0:
        _record_sync_history(workspace_id, user, accepted, data.description, ws_dir,
                             _before_items, _before_shopping)

    # Broadcast data change to all connected clients + push to other members
    notify_event(workspace_id, "inventory_changed",
                 actor_user_id=user["user_id"],
                 ws_payload={"changed_by": user.get("email", "")})

    return {
        "status": "ok" if not conflicts else "conflicts",
        "workspace_id": workspace_id,
        "accepted": accepted,
        "conflicts": [
            {"item": c["item"],
             "table": c.get("table", "items"),
             "your_change": c["client_wanted"].get("quantity", c["client_wanted"].get("shopping_qty", "?")),
             "server_value": c["server_kept"].get("quantity", c["server_kept"].get("shopping_qty", "?"))}
            for c in conflicts
        ],
    }


@app.get("/workspaces/{workspace_id}/conflicts")
def api_get_conflicts(workspace_id: str, limit: int = 50,
                      user: dict = Depends(get_current_user)):
    """Get recent sync conflicts for a workspace."""
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")
    ws_dir = get_workspace_dir(workspace_id)
    log_path = ws_dir / "conflict_log.jsonl"
    if not log_path.exists():
        return []
    lines = log_path.read_text(encoding="utf-8").strip().split("\n")
    entries = [json.loads(line) for line in lines if line.strip()]
    return entries[-limit:]  # Most recent


# ── Snapshot endpoints (scoped to workspace_id) ──

@app.get("/workspaces/{workspace_id}/snapshots")
def api_get_snapshots(workspace_id: str, user: dict = Depends(get_current_user)):
    """List available daily snapshots for a workspace."""
    if not check_permission(workspace_id, user["user_id"], "view"):
        raise HTTPException(403, "Not a member")
    # Snapshots use workspace_id as the "user_id" for snapshot_manager
    return {"workspace_id": workspace_id, "snapshots": list_snapshots(f"workspaces/{workspace_id}")}


@app.post("/workspaces/{workspace_id}/snapshots/restore")
def api_restore_snapshot(workspace_id: str, req: RestoreRequest,
                         user: dict = Depends(get_current_user)):
    """Restore workspace from a daily snapshot.

    Restoring reverts inventory to a prior state. All existing history entries
    (for this workspace) are cleared — they reference changes that no longer
    make sense after the rollback (diffs may not apply cleanly, undo/redo
    would be inconsistent). Start with a clean history after restore.
    """
    if not check_permission(workspace_id, user["user_id"], "edit"):
        raise HTTPException(403, "No edit permission")
    ok = restore_snapshot(f"workspaces/{workspace_id}", req.date)
    if not ok:
        raise HTTPException(404, f"Snapshot not found: {req.date}")

    # Clear all history for this workspace — in-memory tracker + on-disk request dirs
    with _lock:
        to_remove = [rid for rid, e in _requests.items()
                     if e.get("workspace_id") == workspace_id or e.get("user_id") == workspace_id]
        for rid in to_remove:
            del _requests[rid]

    if REQUESTS_DIR.exists():
        for req_dir in REQUESTS_DIR.iterdir():
            request_path = req_dir / "request.json"
            if not request_path.exists():
                continue
            try:
                meta = json.loads(request_path.read_text(encoding="utf-8"))
                if meta.get("user") == workspace_id:
                    shutil.rmtree(req_dir, ignore_errors=True)
            except (json.JSONDecodeError, Exception):
                continue

    notify_event(workspace_id, "inventory_changed",
                 actor_user_id=user["user_id"],
                 ws_payload={"changed_by": "restore"},
                 context={"summary": f"Restored to {req.date}"})
    # Extra broadcast so HistoryView reloads (status change event forces refetch)
    _ws_broadcast_sync(workspace_id, "request_status_changed",
                       request_id="restore", status="completed", message="", summary="")
    return {"status": "ok", "workspace_id": workspace_id, "restored_to": req.date}


# ── Startup ──

# ── WebSocket ──

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query("")):
    """WebSocket for real-time push notifications.

    Auth: token can be in query param (legacy) or first message {"type": "auth", "token": "xxx"}.
    First-message auth is preferred (token not logged in access logs).
    """
    await websocket.accept()

    # Try query param first (legacy), then wait for first-message auth
    user = validate_token(token) if token else None
    if not user:
        try:
            first_msg = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            msg = json.loads(first_msg)
            if msg.get("type") == "auth":
                user = validate_token(msg.get("token", ""))
        except (asyncio.TimeoutError, json.JSONDecodeError, Exception):
            pass
    if not user:
        await websocket.close(code=4001, reason="Invalid token")
        return

    client = None
    try:

        while True:
            # 60s timeout — client must send ping within this window
            data = await asyncio.wait_for(websocket.receive_text(), timeout=60)
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue

            msg_type = msg.get("type")

            if msg_type == "subscribe_workspace":
                ws_id = msg.get("workspace_id", "")
                if ws_id and check_permission(ws_id, user["user_id"], "view"):
                    # Disconnect from previous workspace if any
                    if client:
                        await ws_manager.disconnect(client)
                    client = await ws_manager.connect(websocket, ws_id, user["user_id"])
                    await websocket.send_text(json.dumps({
                        "type": "subscribed",
                        "workspace_id": ws_id,
                    }))
                else:
                    await websocket.send_text(json.dumps({
                        "type": "error",
                        "message": "No access to workspace",
                    }))

            elif msg_type == "unsubscribe":
                if client:
                    await ws_manager.disconnect(client)
                    client = None

            elif msg_type == "ping":
                await websocket.send_text(json.dumps({"type": "pong"}))

    except WebSocketDisconnect:
        print(f"[ws] client disconnected normally")
    except asyncio.TimeoutError:
        print(f"[ws] client timed out (no ping in 60s)")
    except Exception as e:
        print(f"[ws] error: {e}")
    finally:
        if client:
            await ws_manager.disconnect(client)


@app.on_event("startup")
async def startup():
    """Initialize SQLite, capture event loop, test SMTP, start scheduler."""
    global _main_event_loop
    _main_event_loop = asyncio.get_running_loop()
    notifications.set_event_loop(_main_event_loop)

    # Initialize SQLite database + migrate from JSON
    from app.db import init_db, migrate_from_json
    init_db()
    migrate_from_json()
    print("[startup] SQLite database initialized")

    # Report APNs configuration so missing env vars are obvious at boot
    # instead of manifesting later as silent missing push notifications.
    from app import apns
    print(f"[startup] APNs: {apns.configuration_status()}")

    # Test SMTP connection (in thread)
    from app.config import SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS
    if SMTP_USER and SMTP_PASS:
        def _test_smtp():
            import smtplib
            import time
            for attempt in range(3):
                try:
                    if attempt > 0:
                        time.sleep(5)
                    s = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
                    s.ehlo(); s.starttls(); s.ehlo()
                    s.login(SMTP_USER, SMTP_PASS); s.quit()
                    print(f"[startup] SMTP OK ({SMTP_USER} via {SMTP_HOST})")
                    return
                except Exception as e:
                    if attempt < 2:
                        print(f"[startup] SMTP attempt {attempt + 1} failed: {e}, retrying...")
                    else:
                        print(f"[startup] SMTP FAILED after 3 attempts: {e}")
                        print(f"[startup] Email sending may still work — just a connectivity test")
        threading.Thread(target=_test_smtp, daemon=True).start()
    else:
        print("[startup] SMTP not configured")

    # Ensure snapshots exist
    def _ensure_snapshots():
        try:
            run_daily_maintenance()
            print("[startup] snapshot check complete")
        except Exception as e:
            print(f"[startup] snapshot check failed: {e}")
    threading.Thread(target=_ensure_snapshots, daemon=True).start()

    # Daily scheduler
    async def _daily_scheduler():
        while True:
            now = datetime.now()
            target = now.replace(hour=3, minute=0, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep((target - now).total_seconds())
            try:
                run_daily_maintenance()
                print(f"[maintenance] daily maintenance completed at {datetime.now().isoformat()}")
            except Exception as e:
                print(f"[maintenance] error: {e}")

    asyncio.create_task(_daily_scheduler())
