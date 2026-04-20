"""Central notification dispatcher.

All workspace events flow through this single entry point: `notify()`. It is
the only place that knows which delivery channels exist (WebSocket + APNs) and
which event types warrant a push vs. being WebSocket-only.

Adding a new event type:
  1. Add an entry to `EVENTS` (ws_message, push flags, localized templates).
  2. Call `notify(workspace_id, "<event_type>", actor_user_id=..., context={...})`
     from wherever the event fires.
That's it — no other file needs to change.

Design rules:
  - The *actor* (the user who caused the event) is never pushed to themselves.
  - Push title/body are rendered in the workspace's language setting (shared by
    all members of that workspace). WebSocket messages are payload-only and
    unlocalized — clients localize on the other side if needed.
  - When APNs is not configured (no env vars), push is silently skipped;
    WebSocket broadcast still runs.
  - Notify is safe to call from background threads — it schedules the WS
    coroutine on the captured event loop and spawns a daemon thread for APNs
    fan-out so it never blocks the caller.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Callable

from . import apns
from .ws_manager import ws_manager


# ── Event registry ──
#
# Each event type declares:
#   ws_message:  the WebSocket message "type" field clients subscribe to.
#                (Kept separate from the event name so the server can evolve
#                event granularity without breaking existing clients.)
#   push:        whether to fan out APNs pushes for this event.
#   collapse_id: (optional) template for APNs collapse ID — notifications
#                sharing an ID coalesce into a single banner on-device.
#   title/body:  localized templates, keyed by language code. `{actor}`,
#                `{workspace}`, and any context keys from the caller are
#                substituted in. Missing keys render as "" rather than raising.

_LangTemplates = dict[str, dict[str, str]]  # lang -> {title, body}


def _t(en_title: str, en_body: str,
       zh_title: str = "", zh_body: str = "",
       ja_title: str = "", ja_body: str = "") -> _LangTemplates:
    """Compact helper for declaring localized title/body templates."""
    return {
        "en":      {"title": en_title, "body": en_body},
        "zh-Hans": {"title": zh_title or en_title, "body": zh_body or en_body},
        "zh-Hant": {"title": zh_title or en_title, "body": zh_body or en_body},
        "ja":      {"title": ja_title or en_title, "body": ja_body or en_body},
    }


EVENTS: dict[str, dict] = {
    # ── Inventory data changes ──
    "inventory_changed": {
        "ws_message": "workspace_data_changed",
        "push": True,
        # Collapse rapid edits by the same actor in the same workspace into one
        # banner, so a burst of sync writes doesn't spam the screen.
        "collapse_id": "inv:{workspace_id}:{actor_user_id}",
        "templates": _t(
            en_title="{workspace}",
            en_body="{actor} updated the inventory",
            zh_title="{workspace}",
            zh_body="{actor} 更新了库存",
            ja_title="{workspace}",
            ja_body="{actor} が在庫を更新しました",
        ),
    },

    # ── Agent request lifecycle (WS-only — UI indicator, not push-worthy) ──
    "request_status_changed": {
        "ws_message": "request_status_changed",
        "push": False,
    },

    # ── Membership ──
    "member_joined": {
        "ws_message": "workspace_members_changed",
        "push": True,
        "templates": _t(
            en_title="{workspace}",
            en_body="{actor} joined the workspace",
            zh_body="{actor} 加入了工作区",
            ja_body="{actor} がワークスペースに参加しました",
        ),
    },
    "member_left": {
        "ws_message": "workspace_members_changed",
        "push": True,
        "templates": _t(
            en_title="{workspace}",
            en_body="{actor} left the workspace",
            zh_body="{actor} 离开了工作区",
            ja_body="{actor} がワークスペースから退出しました",
        ),
    },
    "member_removed": {
        "ws_message": "workspace_members_changed",
        "push": True,
        "templates": _t(
            en_title="{workspace}",
            en_body="A member was removed from the workspace",
            zh_body="一位成员已被移出工作区",
            ja_body="メンバーがワークスペースから削除されました",
        ),
    },

    # ── Workspace metadata (WS-only — visible in UI, not push-worthy) ──
    "workspace_settings_changed": {
        "ws_message": "workspace_settings_changed",
        "push": False,
    },
}


# ── Event-loop plumbing ──
#
# Background threads (agent tasks, LLM title summarizers) call `notify` too.
# The WebSocket broadcast is an async coroutine that must run on the main
# FastAPI event loop. We capture that loop at startup and schedule work onto
# it via `run_coroutine_threadsafe`.

_main_event_loop: asyncio.AbstractEventLoop | None = None


def set_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Called once from FastAPI startup with the main event loop."""
    global _main_event_loop
    _main_event_loop = loop


# ── Name resolution (lazy to avoid circular imports) ──

def _resolve_actor_name(actor_user_id: str | None) -> str:
    if not actor_user_id:
        return ""
    try:
        from .user_store import get_user_by_id
        u = get_user_by_id(actor_user_id)
        if u:
            return u.get("name") or u.get("email", "").split("@")[0] or ""
    except Exception:
        pass
    return ""


def _filter_by_notification_preferences(user_ids: list[str], event_type: str) -> list[str]:
    """Filter recipient user_ids by their notification preferences.

    All current event types map to the single `notify_inventory_changes`
    column. If a user has it set to 0 they get no push for any of them.
    Future event types (e.g. `comment_added`) can introduce new columns and
    branch here without touching the fan-out logic.
    """
    if not user_ids:
        return []
    try:
        from .db import get_db
        db = get_db()
        placeholders = ",".join("?" * len(user_ids))
        rows = db.execute(
            f"SELECT user_id, notify_inventory_changes FROM users WHERE user_id IN ({placeholders})",
            user_ids,
        ).fetchall()
        enabled = {r["user_id"] for r in rows if r["notify_inventory_changes"]}
        return [uid for uid in user_ids if uid in enabled]
    except Exception as e:
        print(f"[notify] preference filter failed: {e}")
        return user_ids  # Fail open — don't silently drop pushes on DB error.


def _resolve_workspace_meta(workspace_id: str) -> tuple[str, str, list[str]]:
    """Returns (workspace_name, language, member_user_ids)."""
    try:
        from .workspace_store import get_workspace_settings
        from .db import get_db
        settings = get_workspace_settings(workspace_id) or {}
        lang = settings.get("language", "en")
        db = get_db()
        ws_row = db.execute("SELECT name FROM workspaces WHERE workspace_id = ?",
                            (workspace_id,)).fetchone()
        ws_name = ws_row["name"] if ws_row else ""
        member_rows = db.execute(
            "SELECT user_id FROM workspace_members WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
        members = [r["user_id"] for r in member_rows]
        return ws_name, lang, members
    except Exception as e:
        print(f"[notify] failed to resolve workspace {workspace_id}: {e}")
        return "", "en", []


# ── Formatting ──

class _SafeDict(dict):
    """dict.format_map() helper that renders missing keys as '' instead of KeyError."""
    def __missing__(self, key):
        return ""


def _render_template(template: str, ctx: dict) -> str:
    try:
        return template.format_map(_SafeDict(**ctx))
    except Exception:
        return template


def _pick_lang(templates: _LangTemplates, lang: str) -> dict[str, str]:
    if lang in templates:
        return templates[lang]
    # Fall back to language-family match (e.g. "zh" -> "zh-Hans").
    for key in templates:
        if key.startswith(lang[:2]) or lang.startswith(key[:2]):
            return templates[key]
    return templates.get("en", {"title": "", "body": ""})


# ── Public API ──

def notify(workspace_id: str, event_type: str,
           actor_user_id: str | None = None,
           ws_payload: dict | None = None,
           context: dict | None = None) -> None:
    """Dispatch a workspace event to WebSocket subscribers and (optionally) APNs.

    Args:
        workspace_id: The workspace this event belongs to.
        event_type:   A key in `EVENTS`. Unknown keys are logged and ignored.
        actor_user_id: The user who triggered the event. They are excluded
                       from push recipients. Pass None for system events
                       (undo/redo/restore/snapshot maintenance).
        ws_payload:   Extra fields merged into the WebSocket broadcast payload.
                      Clients see `{type, workspace_id, **ws_payload}`.
        context:      Values available for push template interpolation
                      (e.g. `{"summary": "Added 3 items"}`). The actor name,
                      workspace name, etc., are resolved automatically.
    """
    spec = EVENTS.get(event_type)
    if spec is None:
        print(f"[notify] unknown event type: {event_type}")
        return

    ws_msg_type = spec["ws_message"]
    payload = {"type": ws_msg_type, "workspace_id": workspace_id}
    if ws_payload:
        payload.update(ws_payload)

    _broadcast_ws(workspace_id, payload)

    if not spec.get("push"):
        return  # WS-only event; nothing else to do.

    if not apns.is_configured():
        # Log the specific reason once per event so it's obvious in server
        # logs why a push was silently skipped.
        print(f"[notify] push SKIPPED for '{event_type}': apns not configured ({apns.configuration_status()})")
        return

    # APNs fan-out runs in a daemon thread so callers (often themselves
    # background threads or request handlers) don't block on HTTP round-trips.
    threading.Thread(
        target=_push_fanout,
        args=(workspace_id, event_type, spec, actor_user_id, dict(context or {})),
        daemon=True,
    ).start()


def _broadcast_ws(workspace_id: str, payload: dict) -> None:
    loop = _main_event_loop
    if loop is None or loop.is_closed():
        return
    try:
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast(workspace_id, payload),
            loop,
        )
    except RuntimeError:
        pass  # Loop shutting down.


def _push_fanout(workspace_id: str, event_type: str, spec: dict,
                 actor_user_id: str | None, context: dict) -> None:
    """Fan out one event to APNs. Every decision point logs what it saw so a
    missing push can be traced end-to-end from server logs: resolution,
    actor exclusion, preference filtering, token lookup, send result.
    """
    try:
        ws_name, lang, member_ids = _resolve_workspace_meta(workspace_id)
        print(f"[notify] fanout '{event_type}' ws={workspace_id} name='{ws_name}' "
              f"lang={lang} members={len(member_ids)} actor={actor_user_id}")

        recipients = [uid for uid in member_ids if uid and uid != actor_user_id]
        if not recipients:
            print(f"[notify] no recipients after excluding actor — aborting fanout")
            return

        # Respect per-user notification preferences. For now all push events
        # are gated by a single `notify_inventory_changes` flag.
        before_prefs = list(recipients)
        recipients = _filter_by_notification_preferences(recipients, event_type)
        if len(recipients) != len(before_prefs):
            dropped = [u for u in before_prefs if u not in recipients]
            print(f"[notify] {len(dropped)} recipient(s) filtered by preferences: {dropped}")
        if not recipients:
            print(f"[notify] all recipients opted out — aborting fanout")
            return

        # Build context for template substitution.
        full_ctx = {
            "workspace": ws_name,
            "workspace_id": workspace_id,
            "actor": _resolve_actor_name(actor_user_id) or "Someone",
            "actor_user_id": actor_user_id or "",
            **context,
        }

        tmpl = _pick_lang(spec.get("templates", {}), lang)
        title = _render_template(tmpl.get("title", ""), full_ctx)
        body = _render_template(tmpl.get("body", ""), full_ctx)
        if not title and not body:
            print(f"[notify] empty title+body for '{event_type}' — aborting fanout")
            return

        collapse_id = None
        if spec.get("collapse_id"):
            collapse_id = _render_template(spec["collapse_id"], full_ctx)

        custom = {"event": event_type, "workspace_id": workspace_id}

        tokens = apns.tokens_for_users(recipients)
        if not tokens:
            print(f"[notify] {len(recipients)} recipient(s) have NO registered device tokens: {recipients}")
            return

        print(f"[notify] sending '{event_type}' to {len(tokens)} device(s) "
              f"across {len(recipients)} recipient(s)")
        for token, uid in tokens:
            ok = apns.send(token, title=title, body=body,
                           custom=custom, collapse_id=collapse_id)
            print(f"[notify]   → user={uid} token={token[:12]}… {'OK' if ok else 'FAIL'}")
    except Exception as e:
        import traceback
        print(f"[notify] push fan-out failed for {event_type}: {e}")
        traceback.print_exc()
