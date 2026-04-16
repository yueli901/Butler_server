"""Workspace store — multi-user workspace management with invite system.

Workspaces stored at: data/workspaces.json
Each workspace's data at: data/workspaces/<workspace_id>/

Roles: owner, editor
Invite methods: QR code (1-min expiry), email link (single-use, no expiry)
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .config import DATA_DIR

WORKSPACES_FILE = DATA_DIR / "workspaces.json"
WORKSPACES_DIR = DATA_DIR / "workspaces"
QR_INVITE_EXPIRY_SECONDS = 60


# ── Persistence ──

def _load_workspaces() -> dict:
    if WORKSPACES_FILE.exists():
        ws = json.loads(WORKSPACES_FILE.read_text(encoding="utf-8"))
        if _normalize_workspace_members(ws):
            _save_workspaces(ws)
        return ws
    return {}


def _normalize_workspace_members(workspaces: dict) -> bool:
    """Best-effort schema migration for workspace members.

    Ensures each member has `joined_at`:
    - owner: backfill to workspace `created_at` when missing
    - non-owner: backfill to "now" when missing (safer default)
    """
    changed = False
    now_iso = datetime.now().isoformat()
    for ws in workspaces.values():
        ws_created = str(ws.get("created_at", "")).strip() or now_iso
        members = ws.get("members", [])
        if not isinstance(members, list):
            continue
        for m in members:
            if not isinstance(m, dict):
                continue
            joined = str(m.get("joined_at", "")).strip()
            if joined:
                continue
            if m.get("role") == "owner":
                m["joined_at"] = ws_created
            else:
                m["joined_at"] = now_iso
            changed = True
    return changed


def _save_workspaces(ws: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACES_FILE.write_text(json.dumps(ws, ensure_ascii=False, indent=2), encoding="utf-8")


def _workspace_dir(workspace_id: str) -> Path:
    return WORKSPACES_DIR / workspace_id


def _init_workspace_data(workspace_id: str):
    """Create workspace directory with empty CSVs."""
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
    """Generate invite code. QR/email links use long token. Manual entry uses short readable code."""
    if method == "email":
        return secrets.token_urlsafe(24)  # Long, embedded in URL
    # Short, human-readable: 8 chars, no ambiguous characters (0/O, 1/l/I)
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


# ── CRUD ──

def create_workspace(name: str, owner_user_id: str) -> dict:
    """Create a new workspace. Returns workspace dict."""
    workspaces = _load_workspaces()
    ws_id = _generate_id()
    created_at = datetime.now().isoformat()

    ws = {
        "workspace_id": ws_id,
        "name": name.strip() or "Home",
        "members": [
            {"user_id": owner_user_id, "role": "owner", "joined_at": created_at},
        ],
        "settings": {
            "language": "en",
            "reminder_enabled": True,
            "reminder_hour": 9,
            "reminder_minute": 30,
        },
        "invites": [],
        "created_by": owner_user_id,
        "created_at": created_at,
    }

    workspaces[ws_id] = ws
    _save_workspaces(workspaces)
    _init_workspace_data(ws_id)

    # Create initial snapshot so Restore Backup is available immediately
    from .snapshot_manager import create_daily_snapshot
    create_daily_snapshot(f"workspaces/{ws_id}")

    return {"workspace_id": ws_id, "name": ws["name"], "role": "owner"}


def list_user_workspaces(user_id: str) -> list[dict]:
    """List all workspaces a user is a member of."""
    workspaces = _load_workspaces()
    result = []
    for ws in workspaces.values():
        for member in ws.get("members", []):
            if member["user_id"] == user_id:
                defaults = {"language": "en", "reminder_enabled": True, "reminder_hour": 9, "reminder_minute": 30}
                settings = {**defaults, **ws.get("settings", {})}
                result.append({
                    "workspace_id": ws["workspace_id"],
                    "name": ws["name"],
                    "role": member["role"],
                    "member_count": len(ws["members"]),
                    "settings": settings,
                })
                break
    return result


def get_workspace(workspace_id: str) -> dict | None:
    """Get workspace details."""
    workspaces = _load_workspaces()
    return workspaces.get(workspace_id)


def get_workspace_dir(workspace_id: str) -> Path:
    """Get the data directory for a workspace."""
    return _workspace_dir(workspace_id)


def get_workspace_settings(workspace_id: str) -> dict:
    """Get workspace settings. Returns defaults if not set."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return {}
    defaults = {"language": "en", "reminder_enabled": True, "reminder_hour": 9, "reminder_minute": 30}
    settings = ws.get("settings", {})
    return {**defaults, **settings}


def update_workspace_settings(workspace_id: str, settings: dict, user_id: str) -> bool:
    """Update workspace settings. Only owner can change."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return False
    if not _is_owner(ws, user_id):
        return False

    current = ws.get("settings", {})
    allowed_keys = {"language", "reminder_enabled", "reminder_hour", "reminder_minute"}
    for k, v in settings.items():
        if k in allowed_keys:
            current[k] = v
    ws["settings"] = current
    _save_workspaces(workspaces)
    return True


def rename_workspace(workspace_id: str, new_name: str, user_id: str) -> bool:
    """Rename workspace. Only owner can rename."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return False
    if not _is_owner(ws, user_id):
        return False
    ws["name"] = new_name.strip()
    _save_workspaces(workspaces)
    return True


def delete_workspace(workspace_id: str, user_id: str) -> bool:
    """Delete workspace and all data. Only owner can delete."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return False
    if not _is_owner(ws, user_id):
        return False

    del workspaces[workspace_id]
    _save_workspaces(workspaces)

    # Remove data directory
    d = _workspace_dir(workspace_id)
    if d.exists():
        shutil.rmtree(d)
    return True


def leave_workspace(workspace_id: str, user_id: str) -> bool:
    """Leave a workspace. Owner cannot leave (must delete instead)."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return False
    if _is_owner(ws, user_id):
        return False  # Owner cannot leave, must delete

    ws["members"] = [m for m in ws["members"] if m["user_id"] != user_id]
    _save_workspaces(workspaces)
    return True


def remove_member(workspace_id: str, target_user_id: str, requesting_user_id: str) -> bool:
    """Remove a member. Only owner can remove others."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return False
    if not _is_owner(ws, requesting_user_id):
        return False
    if target_user_id == requesting_user_id:
        return False  # Can't remove yourself

    ws["members"] = [m for m in ws["members"] if m["user_id"] != target_user_id]
    _save_workspaces(workspaces)
    return True


# ── Permission checks ──

def _is_owner(ws: dict, user_id: str) -> bool:
    return any(m["user_id"] == user_id and m["role"] == "owner" for m in ws.get("members", []))


def _is_member(ws: dict, user_id: str) -> bool:
    return any(m["user_id"] == user_id for m in ws.get("members", []))


def get_user_role(workspace_id: str, user_id: str) -> str | None:
    """Get user's role in a workspace. Returns 'owner', 'editor', or None."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return None
    for m in ws.get("members", []):
        if m["user_id"] == user_id:
            return m["role"]
    return None


def check_permission(workspace_id: str, user_id: str, action: str) -> bool:
    """Check if user has permission for action in workspace.

    Actions: 'view', 'edit', 'invite', 'rename', 'delete'
    """
    role = get_user_role(workspace_id, user_id)
    if not role:
        return False

    if role == "owner":
        return True  # Owner can do everything

    if role == "editor":
        return action in ("view", "edit")

    return False


# ── Invites ──

def create_invite(workspace_id: str, user_id: str, method: str = "qr") -> dict | None:
    """Create an invite code. method='qr' (1-min expiry) or 'email' (no expiry, single-use).
    Only owner can invite.
    """
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return None
    if not _is_owner(ws, user_id):
        return None

    code = _generate_invite_code(method)
    invite = {
        "code": code,
        "workspace_id": workspace_id,
        "role": "editor",
        "created_by": user_id,
        "created_at": datetime.now().isoformat(),
        "method": method,
    }

    if method == "qr":
        invite["expires_at"] = (datetime.now() + timedelta(seconds=QR_INVITE_EXPIRY_SECONDS)).isoformat()
    else:
        invite["expires_at"] = (datetime.now() + timedelta(hours=24)).isoformat()

    # Clean up expired invites while we're here
    ws["invites"] = [
        inv for inv in ws.get("invites", [])
        if not inv.get("expires_at") or datetime.now() < datetime.fromisoformat(inv["expires_at"])
    ]

    ws["invites"].append(invite)
    _save_workspaces(workspaces)

    return {"code": code, "workspace_name": ws["name"], "expires_at": invite["expires_at"]}


def accept_invite(code: str, user_id: str) -> dict | None:
    """Accept an invite code. Returns workspace info or None if invalid/expired."""
    workspaces = _load_workspaces()

    for ws in workspaces.values():
        for invite in ws.get("invites", []):
            if invite["code"] != code:
                continue

            # Check expiry
            if invite.get("expires_at"):
                if datetime.now() > datetime.fromisoformat(invite["expires_at"]):
                    return None  # Expired

            # Check if already a member
            if _is_member(ws, user_id):
                return {
                    "workspace_id": ws["workspace_id"],
                    "name": ws["name"],
                    "role": get_user_role(ws["workspace_id"], user_id),
                    "already_member": True,
                }

            # Add as member
            ws["members"].append({
                "user_id": user_id,
                "role": invite["role"],
                "joined_at": datetime.now().isoformat(),
            })

            # Remove single-use invite (email invites) or expired QR invites
            ws["invites"] = [inv for inv in ws["invites"] if inv["code"] != code]

            _save_workspaces(workspaces)

            return {
                "workspace_id": ws["workspace_id"],
                "name": ws["name"],
                "role": invite["role"],
                "already_member": False,
            }

    return None  # Code not found


def get_members(workspace_id: str) -> list[dict] | None:
    """Get list of workspace members with roles."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return None

    from .user_store import get_user_by_id
    members = []
    for m in ws.get("members", []):
        user = get_user_by_id(m["user_id"])
        members.append({
            "user_id": m["user_id"],
            "role": m["role"],
            "joined_at": m.get("joined_at"),
            "email": user["email"] if user else "unknown",
            "name": user["name"] if user else "unknown",
        })
    return members


def get_member_joined_at(workspace_id: str, user_id: str) -> str | None:
    """Get member joined_at timestamp in ISO format, if present."""
    workspaces = _load_workspaces()
    ws = workspaces.get(workspace_id)
    if not ws:
        return None
    for m in ws.get("members", []):
        if m.get("user_id") == user_id:
            joined_at = str(m.get("joined_at", "")).strip()
            return joined_at or None
    return None
