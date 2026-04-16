"""User store — SQLite-backed user management with email verification and password reset."""

from __future__ import annotations

import hashlib
import os
import secrets
import smtplib
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

from .config import DATA_DIR, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM
from .db import get_db

SALT_LENGTH = 32
HASH_ITERATIONS = 600_000
CODE_EXPIRY_MINUTES = 10
TOKEN_EXPIRY_DAYS = 30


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


def _make_user_id(email: str) -> str:
    h = hashlib.sha256(email.encode()).hexdigest()[:8]
    return f"user_{h}"


# ── Email ──

def _send_email(to: str, subject: str, html: str, plain: str = "") -> bool:
    if not SMTP_USER or not SMTP_PASS:
        print(f"[email] SMTP not configured — would send to {to}: {subject}")
        return True

    from email.mime.multipart import MIMEMultipart

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = SMTP_FROM or SMTP_USER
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
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background-color:#f5f5f5; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background-color:#f5f5f5; padding:40px 20px;">
    <tr><td align="center">
      <table width="100%" cellpadding="0" cellspacing="0" style="max-width:460px; background-color:#ffffff; border-radius:16px; overflow:hidden; box-shadow:0 2px 8px rgba(0,0,0,0.06);">
        <tr><td style="background:linear-gradient(135deg, #4A90D9 0%, #357ABD 100%); padding:32px 32px 24px; text-align:center;">
          <div style="font-size:28px; margin-bottom:8px;">📦</div>
          <div style="color:#ffffff; font-size:22px; font-weight:700; letter-spacing:-0.3px;">Butler</div>
        </td></tr>
        <tr><td style="padding:32px;">
          <h2 style="margin:0 0 8px; font-size:20px; font-weight:600; color:#1a1a1a;">{title}</h2>
          <p style="margin:0 0 24px; font-size:15px; color:#555; line-height:1.5;">{message}</p>
          <div style="background-color:#f0f4f8; border-radius:12px; padding:20px; text-align:center; margin-bottom:24px;">
            <div style="font-size:36px; font-weight:700; letter-spacing:8px; color:#1a1a1a; font-family:'SF Mono', 'Menlo', 'Courier New', monospace;">{code}</div>
            <div style="font-size:13px; color:#888; margin-top:8px;">Expires in {CODE_EXPIRY_MINUTES} minutes</div>
          </div>
        </td></tr>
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
        title="Verify your email", code=code,
        message="Enter this code in the Butler app to activate your account.",
        footer="If you didn't create a Butler account, you can safely ignore this email.")
    return _send_email(to=email, subject="Butler — Verify your email", html=html,
                       plain=f"Your Butler verification code is: {code}")


def _send_reset_email(email: str, code: str) -> bool:
    html = _email_template(
        title="Reset your password", code=code,
        message="Enter this code in the Butler app to set a new password.",
        footer="If you didn't request a password reset, you can safely ignore this email.")
    return _send_email(to=email, subject="Butler — Password reset", html=html,
                       plain=f"Your Butler password reset code is: {code}")


# ── Password validation ──

def _validate_password(password: str) -> str | None:
    if len(password) < 8:
        return "Password must be at least 8 characters"
    if password.isdigit():
        return "Password cannot be all numbers"
    if password.isalpha():
        return "Password must contain at least one number or symbol"
    return None


# ── Registration ──

def register(email: str, password: str, name: str = "") -> dict | str | None:
    email = email.strip().lower()
    if not email or not password:
        return None

    pw_error = _validate_password(password)
    if pw_error:
        return pw_error

    db = get_db()
    existing = db.execute("SELECT user_id, verified FROM users WHERE email = ?", (email,)).fetchone()

    if existing and existing["verified"]:
        return None  # Already registered and verified

    hash_hex, salt_hex = _hash_password(password)
    code = _generate_code()
    user_id = _make_user_id(email)
    now = datetime.now().isoformat()
    expires = (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()

    if existing:
        # Re-register unverified account
        db.execute("""
            UPDATE users SET name=?, password_hash=?, password_salt=?,
            verification_code=?, verification_expires=?, verify_attempts=0,
            verify_locked_until=NULL, created_at=?, terms_accepted_at=?
            WHERE email=?
        """, (name.strip() or email.split("@")[0], hash_hex, salt_hex,
              code, expires, now, now, email))
    else:
        db.execute("""
            INSERT INTO users (user_id, email, name, password_hash, password_salt,
            verification_code, verification_expires, created_at, terms_accepted_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (user_id, email, name.strip() or email.split("@")[0],
              hash_hex, salt_hex, code, expires, now, now))
    db.commit()

    _send_verification_email(email, code)
    return {"email": email, "needs_verification": True}


def verify_email(email: str, code: str) -> dict | None:
    email = email.strip().lower()
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user or user["verified"]:
        return None

    # Check lockout
    locked_until = user["verify_locked_until"]
    if locked_until and datetime.now() < datetime.fromisoformat(locked_until):
        return None

    stored_code = user["verification_code"]
    expires = user["verification_expires"]
    if not stored_code or not expires:
        return None
    if datetime.now() > datetime.fromisoformat(expires):
        return None

    if code.strip() != stored_code:
        attempts = user["verify_attempts"] + 1
        if attempts >= 3:
            lockout_minutes = 10 * (attempts // 3)
            db.execute("""
                UPDATE users SET verify_attempts=?, verify_locked_until=?,
                verification_code=NULL, verification_expires=NULL WHERE email=?
            """, (attempts, (datetime.now() + timedelta(minutes=lockout_minutes)).isoformat(), email))
        else:
            db.execute("UPDATE users SET verify_attempts=? WHERE email=?", (attempts, email))
        db.commit()
        return None

    # Success — activate
    token = _generate_token()
    token_expires = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
    db.execute("""
        UPDATE users SET verified=1, token=?, token_expires_at=?,
        verification_code=NULL, verification_expires=NULL,
        verify_attempts=0, verify_locked_until=NULL WHERE email=?
    """, (token, token_expires, email))
    db.commit()

    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


def resend_verification(email: str) -> bool:
    email = email.strip().lower()
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ? AND verified = 0", (email,)).fetchone()
    if not user:
        return False

    code = _generate_code()
    expires = (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()
    db.execute("UPDATE users SET verification_code=?, verification_expires=? WHERE email=?",
               (code, expires, email))
    db.commit()
    return _send_verification_email(email, code)


# ── Login ──

def login(email: str, password: str) -> dict | None:
    email = email.strip().lower()
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user or not user["verified"]:
        return None
    if not _verify_password(password, user["password_hash"], user["password_salt"]):
        return None

    token = _generate_token()
    token_expires = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
    db.execute("UPDATE users SET token=?, token_expires_at=? WHERE email=?",
               (token, token_expires, email))
    db.commit()
    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


# ── Password Reset ──

def request_password_reset(email: str) -> bool:
    email = email.strip().lower()
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ? AND verified = 1", (email,)).fetchone()
    if not user:
        return True  # Don't reveal whether email exists

    code = _generate_code()
    expires = (datetime.now() + timedelta(minutes=CODE_EXPIRY_MINUTES)).isoformat()
    db.execute("UPDATE users SET reset_code=?, reset_expires=? WHERE email=?",
               (code, expires, email))
    db.commit()
    _send_reset_email(email, code)
    return True


def reset_password(email: str, code: str, new_password: str) -> dict | None:
    email = email.strip().lower()
    if not new_password or _validate_password(new_password):
        return None

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user:
        return None

    if not user["reset_code"] or not user["reset_expires"]:
        return None
    if datetime.now() > datetime.fromisoformat(user["reset_expires"]):
        return None
    if code.strip() != user["reset_code"]:
        return None

    hash_hex, salt_hex = _hash_password(new_password)
    token = _generate_token()
    token_expires = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
    db.execute("""
        UPDATE users SET password_hash=?, password_salt=?, token=?, token_expires_at=?,
        reset_code=NULL, reset_expires=NULL WHERE email=?
    """, (hash_hex, salt_hex, token, token_expires, email))
    db.commit()
    return {"user_id": user["user_id"], "email": email, "name": user["name"], "token": token}


# ── Token validation (O(1) via index) ──

def validate_token(token: str) -> dict | None:
    if not token:
        return None
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE token = ? AND verified = 1", (token,)).fetchone()
    if not user:
        return None

    expires = user["token_expires_at"]
    if expires and datetime.now() > datetime.fromisoformat(expires):
        return None

    # Sliding window — extend expiry
    new_expires = (datetime.now() + timedelta(days=TOKEN_EXPIRY_DAYS)).isoformat()
    db.execute("UPDATE users SET token_expires_at=? WHERE user_id=?",
               (new_expires, user["user_id"]))
    db.commit()

    return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}


# ── Account management ──

def delete_user(email: str) -> bool:
    email = email.strip().lower()
    db = get_db()
    user = db.execute("SELECT user_id FROM users WHERE email = ?", (email,)).fetchone()
    if not user:
        return False

    user_id = user["user_id"]

    # Remove from all workspaces
    db.execute("DELETE FROM workspace_members WHERE user_id = ?", (user_id,))
    # Delete user
    db.execute("DELETE FROM users WHERE email = ?", (email,))
    db.commit()

    # Clean up personal data directory
    import shutil
    ws = DATA_DIR / user_id
    if ws.exists():
        shutil.rmtree(ws)
    return True


def get_user_by_id(user_id: str) -> dict | None:
    db = get_db()
    user = db.execute("SELECT user_id, email, name FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if not user:
        return None
    return {"user_id": user["user_id"], "email": user["email"], "name": user["name"]}
