"""User store — JSON file-based user management with password hashing and token auth.

User data stored at: data/users.json
Each user gets a workspace at: data/<user_id>/

No external dependencies — uses stdlib hashlib + secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import DATA_DIR

USERS_FILE = DATA_DIR / "users.json"
SALT_LENGTH = 32
HASH_ITERATIONS = 600_000  # OWASP 2023 recommendation for PBKDF2-SHA256


def _load_users() -> dict:
    if USERS_FILE.exists():
        return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    return {}


def _save_users(users: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    """Hash password with PBKDF2-SHA256. Returns (hash_hex, salt_hex)."""
    if salt is None:
        salt = os.urandom(SALT_LENGTH)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, HASH_ITERATIONS)
    return dk.hex(), salt.hex()


def _verify_password(password: str, hash_hex: str, salt_hex: str) -> bool:
    salt = bytes.fromhex(salt_hex)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, HASH_ITERATIONS)
    return dk.hex() == hash_hex


def _generate_token() -> str:
    return secrets.token_urlsafe(32)


def _make_user_id(email: str) -> str:
    """Generate a filesystem-safe user_id from email."""
    # Use a short hash of email for uniqueness, prefixed for readability
    h = hashlib.sha256(email.encode()).hexdigest()[:8]
    return f"user_{h}"


def _init_workspace(user_id: str):
    """Create workspace directory with empty CSVs for a new user."""
    ws = DATA_DIR / user_id
    ws.mkdir(parents=True, exist_ok=True)

    items_path = ws / "items.csv"
    if not items_path.exists():
        items_path.write_text(
            "name,quantity,unit,location,expiry_date,low_stock_threshold,category,tags,updated_at,notes\n",
            encoding="utf-8")

    shopping_path = ws / "shopping.csv"
    if not shopping_path.exists():
        shopping_path.write_text(
            "name,shopping_qty,unit\n",
            encoding="utf-8")

    # Generate initial metadata
    from .csv_metadata import write_metadata_files
    write_metadata_files(ws)


# ── Public API ──

def register(email: str, password: str, name: str = "") -> dict | None:
    """Register a new user. Returns user dict with token, or None if email taken."""
    email = email.strip().lower()
    if not email or not password:
        return None

    users = _load_users()
    if email in users:
        return None  # Already registered

    hash_hex, salt_hex = _hash_password(password)
    token = _generate_token()
    user_id = _make_user_id(email)

    user = {
        "user_id": user_id,
        "email": email,
        "name": name.strip() or email.split("@")[0],
        "password_hash": hash_hex,
        "password_salt": salt_hex,
        "token": token,
        "created_at": datetime.now().isoformat(),
    }

    users[email] = user
    _save_users(users)

    # Create workspace with empty CSVs
    _init_workspace(user_id)

    return {"user_id": user_id, "email": email, "name": user["name"], "token": token}


def login(email: str, password: str) -> dict | None:
    """Authenticate user. Returns user dict with token, or None if invalid."""
    email = email.strip().lower()
    users = _load_users()
    user = users.get(email)
    if not user:
        return None

    if not _verify_password(password, user["password_hash"], user["password_salt"]):
        return None

    # Rotate token on each login
    token = _generate_token()
    user["token"] = token
    _save_users(users)

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


def validate_token(token: str) -> dict | None:
    """Validate a bearer token. Returns user dict or None."""
    if not token:
        return None

    users = _load_users()
    for user in users.values():
        if user.get("token") == token:
            return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}

    return None


def delete_user(email: str) -> bool:
    """Delete a user account and all their data."""
    email = email.strip().lower()
    users = _load_users()
    user = users.pop(email, None)
    if not user:
        return False

    _save_users(users)

    # Remove workspace
    import shutil
    ws = DATA_DIR / user["user_id"]
    if ws.exists():
        shutil.rmtree(ws)

    return True


def get_user_by_id(user_id: str) -> dict | None:
    """Look up user by user_id."""
    users = _load_users()
    for user in users.values():
        if user.get("user_id") == user_id:
            return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}
    return None


