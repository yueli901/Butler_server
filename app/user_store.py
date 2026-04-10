"""User store — JSON file-based user management with email verification and password reset.

User data stored at: data/users.json
Each user gets a workspace at: data/<user_id>/

Verification codes and reset codes are stored in the user record with expiry.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import secrets
import smtplib
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM

USERS_FILE = DATA_DIR / "users.json"
SALT_LENGTH = 32
HASH_ITERATIONS = 600_000
CODE_LENGTH = 6
CODE_EXPIRY_MINUTES = 10


# ── Persistence ──

def _load_users() -> dict:
    if USERS_FILE.exists():
        return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    return {}


def _save_users(users: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")


# ── Crypto ──

def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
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


def _generate_code() -> str:
    return str(random.randint(100000, 999999))


def _make_user_id(email: str) -> str:
    h = hashlib.sha256(email.encode()).hexdigest()[:8]
    return f"user_{h}"


# ── Email ──

def _send_email(to: str, subject: str, body: str) -> bool:
    """Send email via SMTP. Returns True on success."""
    if not SMTP_USER or not SMTP_PASS:
        print(f"[email] SMTP not configured — would send to {to}: {subject} / {body}")
        return True  # Pretend success for dev/testing

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM
    msg["To"] = to

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
        print(f"[email] sent to {to}: {subject}")
        return True
    except Exception as e:
        print(f"[email] failed to send to {to}: {e}")
        return False


def _send_verification_email(email: str, code: str) -> bool:
    return _send_email(
        to=email,
        subject="Butler — Verify your email",
        body=f"Your verification code is: {code}\n\nThis code expires in {CODE_EXPIRY_MINUTES} minutes.\n\nIf you didn't create a Butler account, you can ignore this email.",
    )


def _send_reset_email(email: str, code: str) -> bool:
    return _send_email(
        to=email,
        subject="Butler — Password reset",
        body=f"Your password reset code is: {code}\n\nThis code expires in {CODE_EXPIRY_MINUTES} minutes.\n\nIf you didn't request a password reset, you can ignore this email.",
    )


# ── Workspace ──

def _init_workspace(user_id: str):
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

    from .csv_metadata import write_metadata_files
    write_metadata_files(ws)


# ── Registration (2-step: register → verify) ──

def register(email: str, password: str, name: str = "") -> dict | None:
    """Step 1: Register a new user (unverified). Sends verification code. Returns status dict or None if email taken."""
    email = email.strip().lower()
    if not email or not password:
        return None

    users = _load_users()

    # If email exists and is verified, reject
    if email in users and users[email].get("verified", False):
        return None

    # If email exists but unverified, allow re-registration (overwrite)
    hash_hex, salt_hex = _hash_password(password)
    code = _generate_code()
    user_id = _make_user_id(email)

    user = {
        "user_id": user_id,
        "email": email,
        "name": name.strip() or email.split("@")[0],
        "password_hash": hash_hex,
        "password_salt": salt_hex,
        "token": None,  # No token until verified
        "verified": False,
        "verification_code": code,
        "verification_expires": (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat(),
        "created_at": datetime.now().isoformat(),
    }

    users[email] = user
    _save_users(users)

    # Send verification email
    _send_verification_email(email, code)

    return {"email": email, "needs_verification": True}


def verify_email(email: str, code: str) -> dict | None:
    """Step 2: Verify email with 6-digit code. Returns user dict with token on success."""
    email = email.strip().lower()
    users = _load_users()
    user = users.get(email)
    if not user:
        return None

    if user.get("verified", False):
        return None  # Already verified

    # Check code
    stored_code = user.get("verification_code")
    expires = user.get("verification_expires")
    if not stored_code or not expires:
        return None

    if datetime.now() > datetime.fromisoformat(expires):
        return None  # Code expired

    if code.strip() != stored_code:
        return None  # Wrong code

    # Activate account
    token = _generate_token()
    user["verified"] = True
    user["token"] = token
    user.pop("verification_code", None)
    user.pop("verification_expires", None)
    _save_users(users)

    # Create workspace
    _init_workspace(user["user_id"])

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


def resend_verification(email: str) -> bool:
    """Resend verification code for an unverified account."""
    email = email.strip().lower()
    users = _load_users()
    user = users.get(email)
    if not user or user.get("verified", False):
        return False

    code = _generate_code()
    user["verification_code"] = code
    user["verification_expires"] = (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()
    _save_users(users)

    return _send_verification_email(email, code)


# ── Login ──

def login(email: str, password: str) -> dict | None:
    """Authenticate user. Rejects unverified accounts."""
    email = email.strip().lower()
    users = _load_users()
    user = users.get(email)
    if not user:
        return None

    if not user.get("verified", False):
        return None  # Must verify first

    if not _verify_password(password, user["password_hash"], user["password_salt"]):
        return None

    token = _generate_token()
    user["token"] = token
    _save_users(users)

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


# ── Password Reset ──

def request_password_reset(email: str) -> bool:
    """Send a password reset code to the email. Returns True if sent (even if email not found, for security)."""
    email = email.strip().lower()
    users = _load_users()
    user = users.get(email)

    if not user or not user.get("verified", False):
        # Don't reveal whether email exists
        return True

    code = _generate_code()
    user["reset_code"] = code
    user["reset_expires"] = (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()
    _save_users(users)

    _send_reset_email(email, code)
    return True


def reset_password(email: str, code: str, new_password: str) -> dict | None:
    """Reset password with code. Returns user dict with new token on success."""
    email = email.strip().lower()
    if not new_password:
        return None

    users = _load_users()
    user = users.get(email)
    if not user:
        return None

    stored_code = user.get("reset_code")
    expires = user.get("reset_expires")
    if not stored_code or not expires:
        return None

    if datetime.now() > datetime.fromisoformat(expires):
        return None  # Expired

    if code.strip() != stored_code:
        return None  # Wrong code

    # Update password
    hash_hex, salt_hex = _hash_password(new_password)
    user["password_hash"] = hash_hex
    user["password_salt"] = salt_hex

    # Clear reset code and generate new token
    user.pop("reset_code", None)
    user.pop("reset_expires", None)
    token = _generate_token()
    user["token"] = token
    _save_users(users)

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


# ── Token validation ──

def validate_token(token: str) -> dict | None:
    if not token:
        return None
    users = _load_users()
    for user in users.values():
        if user.get("token") == token and user.get("verified", False):
            return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}
    return None


# ── Account management ──

def delete_user(email: str) -> bool:
    email = email.strip().lower()
    users = _load_users()
    user = users.pop(email, None)
    if not user:
        return False
    _save_users(users)
    import shutil
    ws = DATA_DIR / user["user_id"]
    if ws.exists():
        shutil.rmtree(ws)
    return True


def get_user_by_id(user_id: str) -> dict | None:
    users = _load_users()
    for user in users.values():
        if user.get("user_id") == user_id:
            return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}
    return None
