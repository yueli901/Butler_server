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
TOKEN_EXPIRY_DAYS = 30


# ── Persistence ──

def _load_users() -> dict:
    if USERS_FILE.exists():
        try:
            text = USERS_FILE.read_text(encoding="utf-8").strip()
            if text:
                return json.loads(text)
        except (json.JSONDecodeError, Exception):
            print(f"[user_store] WARNING: corrupted users.json, returning empty")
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
    return str(secrets.randbelow(900000) + 100000)


def _set_token(user: dict) -> str:
    """Generate a new token with expiry and store it on the user dict."""
    token = _generate_token()
    user["token"] = token
    user["token_expires_at"] = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
    return token


def _make_user_id(email: str) -> str:
    h = hashlib.sha256(email.encode()).hexdigest()[:8]
    return f"user_{h}"


# ── Email ──

def _send_email(to: str, subject: str, html: str, plain: str = "") -> bool:
    """Send HTML email via SMTP. Returns True on success."""
    if not SMTP_USER or not SMTP_PASS:
        print(f"[email] SMTP not configured — would send to {to}: {subject}")
        return True

    from email.mime.multipart import MIMEMultipart

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM or SMTP_USER  # Fall back to login email
    msg["To"] = to

    if plain:
        msg.attach(MIMEText(plain, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))

    try:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15)
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)
        server.quit()
        print(f"[email] sent to {to}: {subject}")
        return True
    except Exception as e:
        print(f"[email] failed to send to {to}: {e}")
        return False


def _email_template(title: str, code: str, message: str, footer: str) -> str:
    """Generate a clean HTML email template."""
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background-color:#f5f5f5; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background-color:#f5f5f5; padding:40px 20px;">
    <tr><td align="center">
      <table width="100%" cellpadding="0" cellspacing="0" style="max-width:460px; background-color:#ffffff; border-radius:16px; overflow:hidden; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
        <!-- Header -->
        <tr><td style="background:linear-gradient(135deg, #4A90D9 0%, #357ABD 100%); padding:32px 32px 24px; text-align:center;">
          <div style="font-size:28px; margin-bottom:8px;">📦</div>
          <div style="color:#ffffff; font-size:22px; font-weight:700; letter-spacing:-0.3px;">Butler</div>
        </td></tr>
        <!-- Body -->
        <tr><td style="padding:32px;">
          <h2 style="margin:0 0 8px; font-size:20px; font-weight:600; color:#1a1a1a;">{title}</h2>
          <p style="margin:0 0 24px; font-size:15px; color:#555; line-height:1.5;">{message}</p>
          <!-- Code box -->
          <div style="background-color:#f0f4f8; border-radius:12px; padding:20px; text-align:center; margin-bottom:24px;">
            <div style="font-size:36px; font-weight:700; letter-spacing:8px; color:#1a1a1a; font-family:'SF Mono', 'Menlo', 'Courier New', monospace;">{code}</div>
            <div style="font-size:13px; color:#888; margin-top:8px;">Expires in {CODE_EXPIRY_MINUTES} minutes</div>
          </div>
        </td></tr>
        <!-- Footer -->
        <tr><td style="padding:0 32px 32px;">
          <div style="border-top:1px solid #eee; padding-top:16px;">
            <p style="margin:0; font-size:12px; color:#999; line-height:1.5;">{footer}</p>
          </div>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""


def _send_verification_email(email: str, code: str) -> bool:
    html = _email_template(
        title="Verify your email",
        code=code,
        message="Enter this code in the Butler app to activate your account.",
        footer="If you didn't create a Butler account, you can safely ignore this email.",
    )
    plain = f"Your Butler verification code is: {code}\nExpires in {CODE_EXPIRY_MINUTES} minutes."
    return _send_email(to=email, subject="Butler — Verify your email", html=html, plain=plain)


def _send_reset_email(email: str, code: str) -> bool:
    html = _email_template(
        title="Reset your password",
        code=code,
        message="Enter this code in the Butler app to set a new password.",
        footer="If you didn't request a password reset, you can safely ignore this email.",
    )
    plain = f"Your Butler password reset code is: {code}\nExpires in {CODE_EXPIRY_MINUTES} minutes."
    return _send_email(to=email, subject="Butler — Password reset", html=html, plain=plain)


# ── Workspace ──

def _init_workspace(user_id: str):
    ws = DATA_DIR / user_id
    ws.mkdir(parents=True, exist_ok=True)

    items_path = ws / "items.csv"
    if not items_path.exists():
        items_path.write_text(
            "name,quantity,unit,location,expiry_date,low_stock_threshold,category,tags,updated_at,notes,_version\n",
            encoding="utf-8")

    shopping_path = ws / "shopping.csv"
    if not shopping_path.exists():
        shopping_path.write_text(
            "name,shopping_qty,unit,updated_at,_version\n",
            encoding="utf-8")

    from .csv_metadata import write_metadata_files
    write_metadata_files(ws)


# ── Registration (2-step: register → verify) ──

def _validate_password(password: str) -> str | None:
    """Returns error message if password is too weak, None if OK."""
    if len(password) < 8:
        return "Password must be at least 8 characters"
    if password.isdigit():
        return "Password cannot be all numbers"
    if password.isalpha():
        return "Password must contain at least one number or symbol"
    return None


def register(email: str, password: str, name: str = "") -> dict | str | None:
    """Step 1: Register a new user. Returns status dict, error string, or None if email taken."""
    email = email.strip().lower()
    if not email or not password:
        return None

    pw_error = _validate_password(password)
    if pw_error:
        return pw_error  # Return error string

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
        "terms_accepted_at": datetime.now().isoformat(),  # Legal: user agreed to Terms + Privacy Policy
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

    # Check lockout first
    locked_until = user.get("verify_locked_until")
    if locked_until and datetime.now() < datetime.fromisoformat(locked_until):
        return None  # Still locked out

    # Check code
    stored_code = user.get("verification_code")
    expires = user.get("verification_expires")
    if not stored_code or not expires:
        return None

    if datetime.now() > datetime.fromisoformat(expires):
        return None  # Code expired

    if code.strip() != stored_code:
        # Escalating lockout: 10min after 3 failures, 30min after 6, 60min after 9...
        attempts = user.get("verify_attempts", 0) + 1
        user["verify_attempts"] = attempts
        if attempts >= 3:
            lockout_minutes = 10 * (attempts // 3)
            user["verify_locked_until"] = (datetime.now() + timedelta(minutes=lockout_minutes)).isoformat()
            user["verification_code"] = None
            user["verification_expires"] = None
        _save_users(users)
        return None

    # Activate account
    user["verified"] = True
    token = _set_token(user)
    user.pop("verification_code", None)
    user.pop("verification_expires", None)
    user.pop("verify_attempts", None)
    user.pop("verify_locked_until", None)
    _save_users(users)

    # No workspace created here — user creates workspaces explicitly via POST /workspaces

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

    token = _set_token(user)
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
    pw_error = _validate_password(new_password)
    if pw_error:
        return None  # Silently reject weak password on reset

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
    token = _set_token(user)
    _save_users(users)

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


# ── Token validation ──

def validate_token(token: str) -> dict | None:
    if not token:
        return None
    users = _load_users()
    for user in users.values():
        if user.get("token") == token and user.get("verified", False):
            # Check expiry
            expires = user.get("token_expires_at")
            if expires and datetime.now() > datetime.fromisoformat(expires):
                return None  # Token expired — must re-login

            # Sliding window: extend expiry on each use
            user["token_expires_at"] = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
            _save_users(users)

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

    # Remove user from all shared workspaces
    user_id = user["user_id"]
    try:
        from .workspace_store import _load_workspaces, _save_workspaces
        workspaces = _load_workspaces()
        for ws in workspaces.values():
            ws["members"] = [m for m in ws.get("members", []) if m["user_id"] != user_id]
        _save_workspaces(workspaces)
    except Exception as e:
        print(f"[user_store] failed to remove user from workspaces: {e}")

    import shutil
    ws = DATA_DIR / user_id
    if ws.exists():
        shutil.rmtree(ws)
    return True


def get_user_by_id(user_id: str) -> dict | None:
    users = _load_users()
    for user in users.values():
        if user.get("user_id") == user_id:
            return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}
    return None
