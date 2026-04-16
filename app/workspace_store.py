"""Workspace store — SQLite-backed multi-user workspace management with invite system.

Workspace data (CSVs) still lives at: data/workspaces/<workspace_id>/
Metadata (members, invites, settings) is in SQLite.
"""

from __future__ import annotations

import json
import secrets
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .config import DATA_DIR
from .db import get_db

WORKSPACES_DIR = DATA_DIR / "workspaces"
QR_INVITE_EXPIRY_SECONDS = 60

DEFAULT_SETTINGS = {"language": "en", "reminder_enabled": True, "reminder_hour": 9, "reminder_minute": 30}


def _workspace_dir(workspace_id: str) -> Path:
    return WORKSPACES_DIR / workspace_id


def _init_workspace_data(workspace_id: str):
    d = _workspace_dir(workspace_id)
    d.mkdir(parents=True, exist_ok=True)

    items = d / "items.csv"
    if not items.exists():
        items.write_text(
            "name,quantity,unit,location,expiry_date,low_stock_threshold,category,tags,updated_at,notes,_version\n",
            encoding="utf-8")

    shopping = d / "shopping.csv"
    if not shopping.exists():
        shopping.write_text("name,shopping_qty,unit,updated_at,_version\n", encoding="utf-8")

    from .csv_metadata import write_metadata_files
    write_metadata_files(d)


def _generate_id() -> str:
    return f"ws_{secrets.token_hex(8)}"


def _generate_invite_code(method: str = "qr") -> str:
    if method == "email":
        return secrets.token_urlsafe(24)
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


# ── CRUD ──

def create_workspace(name: str, owner_user_id: str) -> dict:
    db = get_db()
    ws_id = _generate_id()
    now = datetime.now().isoformat()
    settings = json.dumps(DEFAULT_SETTINGS, ensure_ascii=False)

    db.execute("INSERT INTO workspaces (workspace_id, name, created_by, created_at, settings_json) VALUES (?, ?, ?, ?, ?)",
               (ws_id, name.strip() or "Home", owner_user_id, now, settings))
    db.execute("INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, ?, ?)",
               (ws_id, owner_user_id, "owner", now))
    db.commit()

    _init_workspace_data(ws_id)

    from .snapshot_manager import create_daily_snapshot
    create_daily_snapshot(f"workspaces/{ws_id}")

    return {"workspace_id": ws_id, "name": name.strip() or "Home", "role": "owner"}


def list_user_workspaces(user_id: str) -> list[dict]:
    db = get_db()
    rows = db.execute("""
        SELECT w.workspace_id, w.name, w.settings_json, m.role,
               (SELECT COUNT(*) FROM workspace_members WHERE workspace_id = w.workspace_id) as member_count
        FROM workspaces w
        JOIN workspace_members m ON w.workspace_id = m.workspace_id
        WHERE m.user_id = ?
    """, (user_id,)).fetchall()

    result = []
    for r in rows:
        settings = {**DEFAULT_SETTINGS, **json.loads(r["settings_json"] or "{}")}
        result.append({
            "workspace_id": r["workspace_id"],
            "name": r["name"],
            "role": r["role"],
            "member_count": r["member_count"],
            "settings": settings,
        })
    return result


def get_workspace(workspace_id: str) -> dict | None:
    db = get_db()
    ws = db.execute("SELECT * FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    return dict(ws) if ws else None


def get_workspace_dir(workspace_id: str) -> Path:
    return _workspace_dir(workspace_id)


def get_workspace_settings(workspace_id: str) -> dict:
    db = get_db()
    ws = db.execute("SELECT settings_json FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if not ws:
        return {}
    return {**DEFAULT_SETTINGS, **json.loads(ws["settings_json"] or "{}")}


def update_workspace_settings(workspace_id: str, settings: dict, user_id: str) -> bool:
    if get_user_role(workspace_id, user_id) != "owner":
        return False
    db = get_db()
    ws = db.execute("SELECT settings_json FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if not ws:
        return False

    current = json.loads(ws["settings_json"] or "{}")
    allowed_keys = {"language", "reminder_enabled", "reminder_hour", "reminder_minute"}
    for k, v in settings.items():
        if k in allowed_keys:
            current[k] = v

    db.execute("UPDATE workspaces SET settings_json = ? WHERE workspace_id = ?",
               (json.dumps(current, ensure_ascii=False), workspace_id))
    db.commit()
    return True


def rename_workspace(workspace_id: str, new_name: str, user_id: str) -> bool:
    if get_user_role(workspace_id, user_id) != "owner":
        return False
    db = get_db()
    db.execute("UPDATE workspaces SET name = ? WHERE workspace_id = ?",
               (new_name.strip(), workspace_id))
    db.commit()
    return True


def delete_workspace(workspace_id: str, user_id: str) -> bool:
    if get_user_role(workspace_id, user_id) != "owner":
        return False
    db = get_db()
    db.execute("DELETE FROM workspaces WHERE workspace_id = ?", (workspace_id,))
    db.commit()

    d = _workspace_dir(workspace_id)
    if d.exists():
        shutil.rmtree(d)
    return True


def leave_workspace(workspace_id: str, user_id: str) -> bool:
    if get_user_role(workspace_id, user_id) == "owner":
        return False
    db = get_db()
    db.execute("DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
               (workspace_id, user_id))
    db.commit()
    return True


def remove_member(workspace_id: str, target_user_id: str, requesting_user_id: str) -> bool:
    if get_user_role(workspace_id, requesting_user_id) != "owner":
        return False
    if target_user_id == requesting_user_id:
        return False
    db = get_db()
    db.execute("DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
               (workspace_id, target_user_id))
    db.commit()
    return True


# ── Permission checks ──

def get_user_role(workspace_id: str, user_id: str) -> str | None:
    db = get_db()
    row = db.execute("SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                     (workspace_id, user_id)).fetchone()
    return row["role"] if row else None


def check_permission(workspace_id: str, user_id: str, action: str) -> bool:
    role = get_user_role(workspace_id, user_id)
    if not role:
        return False
    if role == "owner":
        return True
    if role == "editor":
        return action in ("view", "edit")
    return False


# ── Invites ──

def create_invite(workspace_id: str, user_id: str, method: str = "qr") -> dict | None:
    if get_user_role(workspace_id, user_id) != "owner":
        return None
    db = get_db()
    ws = db.execute("SELECT name FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if not ws:
        return None

    code = _generate_invite_code(method)
    now = datetime.now().isoformat()
    if method == "qr":
        expires_at = (datetime.now() + timedelta(seconds=QR_INVITE_EXPIRY_SECONDS)).isoformat()
    else:
        expires_at = (datetime.now() + timedelta(hours=24)).isoformat()

    db.execute("""
        INSERT INTO workspace_invites (code, workspace_id, role, created_by, created_at, method, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (code, workspace_id, "editor", user_id, now, method, expires_at))

    # Clean expired invites
    db.execute("DELETE FROM workspace_invites WHERE expires_at IS NOT NULL AND expires_at < ?",
               (datetime.now().isoformat(),))
    db.commit()

    return {"code": code, "workspace_name": ws["name"], "expires_at": expires_at}


def accept_invite(code: str, user_id: str) -> dict | None:
    db = get_db()
    invite = db.execute("SELECT * FROM workspace_invites WHERE code = ? AND used = 0", (code,)).fetchone()
    if not invite:
        return None

    # Check expiry
    if invite["expires_at"] and datetime.now() > datetime.fromisoformat(invite["expires_at"]):
        return None

    workspace_id = invite["workspace_id"]
    ws = db.execute("SELECT name FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if not ws:
        return None

    # Check if already a member
    existing = db.execute("SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                          (workspace_id, user_id)).fetchone()
    if existing:
        return {
            "workspace_id": workspace_id,
            "name": ws["name"],
            "role": existing["role"],
            "already_member": True,
        }

    # Add as member
    db.execute("INSERT INTO workspace_members (workspace_id, user_id, role, joined_at) VALUES (?, ?, ?, ?)",
               (workspace_id, user_id, invite["role"], datetime.now().isoformat()))

    # Mark invite as used
    db.execute("UPDATE workspace_invites SET used = 1 WHERE code = ?", (code,))
    db.commit()

    return {
        "workspace_id": workspace_id,
        "name": ws["name"],
        "role": invite["role"],
        "already_member": False,
    }


def get_members(workspace_id: str) -> list[dict] | None:
    db = get_db()
    ws = db.execute("SELECT workspace_id FROM workspaces WHERE workspace_id = ?", (workspace_id,)).fetchone()
    if not ws:
        return None

    rows = db.execute("""
        SELECT m.user_id, m.role, m.joined_at, u.email, u.name
        FROM workspace_members m
        LEFT JOIN users u ON m.user_id = u.user_id
        WHERE m.workspace_id = ?
    """, (workspace_id,)).fetchall()

    return [{
        "user_id": r["user_id"],
        "role": r["role"],
        "joined_at": r["joined_at"],
        "email": r["email"] or "unknown",
        "name": r["name"] or "unknown",
    } for r in rows]


def get_member_joined_at(workspace_id: str, user_id: str) -> str | None:
    db = get_db()
    row = db.execute("SELECT joined_at FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                     (workspace_id, user_id)).fetchone()
    return row["joined_at"] if row else None
