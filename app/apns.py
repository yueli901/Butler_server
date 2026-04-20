"""APNs (Apple Push Notification service) transport layer.

Sends push notifications via HTTP/2 using JWT auth with a .p8 key. This module
is intentionally thin: it handles *delivery* to a single device token only.
Fan-out decisions (which workspace members to notify, what locale to use,
which event types warrant a push) live in `app.notifications`.

Configuration via env vars:
  APNS_KEY_PATH    — path to AuthKey_ABC1234567.p8 file
  APNS_KEY_ID      — the key ID from Apple Developer (10-char)
  APNS_TEAM_ID     — your Apple Developer team ID (10-char)
  APNS_BUNDLE_ID   — app bundle identifier (default: org.greybay.butler)
  APNS_USE_SANDBOX — "1" to use sandbox server (TestFlight/dev), else production

Without APNS_KEY_PATH set, `send(...)` is a no-op returning False — callers
do not need to guard.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

try:
    import jwt  # PyJWT
    import httpx
except ImportError:
    jwt = None
    httpx = None

APNS_KEY_PATH = os.environ.get("APNS_KEY_PATH", "")
APNS_KEY_ID = os.environ.get("APNS_KEY_ID", "")
APNS_TEAM_ID = os.environ.get("APNS_TEAM_ID", "")
APNS_BUNDLE_ID = os.environ.get("APNS_BUNDLE_ID", "org.greybay.butler")
APNS_USE_SANDBOX = os.environ.get("APNS_USE_SANDBOX", "0") == "1"

APNS_HOST = "api.sandbox.push.apple.com" if APNS_USE_SANDBOX else "api.push.apple.com"

# JWT tokens for APNs are valid up to 60 min; refresh at 50 to leave margin.
_cached_jwt: str | None = None
_cached_jwt_expires_at: float = 0


def is_configured() -> bool:
    return bool(APNS_KEY_PATH) and bool(APNS_KEY_ID) and bool(APNS_TEAM_ID) and jwt is not None and httpx is not None


def configuration_status() -> str:
    """Human-readable diagnostic for `is_configured()` — lists whichever env
    vars or deps are missing. Call from logs when a push is skipped so we
    know *why* at a glance.
    """
    missing: list[str] = []
    if not APNS_KEY_PATH: missing.append("APNS_KEY_PATH")
    if not APNS_KEY_ID: missing.append("APNS_KEY_ID")
    if not APNS_TEAM_ID: missing.append("APNS_TEAM_ID")
    if jwt is None: missing.append("PyJWT (pip install PyJWT)")
    if httpx is None: missing.append("httpx[http2] (pip install 'httpx[http2]')")
    if missing:
        return "missing: " + ", ".join(missing)
    return f"ok (host={APNS_HOST}, topic={APNS_BUNDLE_ID}, sandbox={APNS_USE_SANDBOX})"


def _get_jwt() -> str | None:
    global _cached_jwt, _cached_jwt_expires_at
    now = time.time()
    if _cached_jwt and now < _cached_jwt_expires_at:
        return _cached_jwt

    if not is_configured():
        return None

    try:
        key_path = Path(APNS_KEY_PATH)
        if not key_path.exists():
            print(f"[apns] key file not found: {APNS_KEY_PATH}")
            return None
        private_key = key_path.read_text()

        token = jwt.encode(
            {"iss": APNS_TEAM_ID, "iat": int(now)},
            private_key,
            algorithm="ES256",
            headers={"kid": APNS_KEY_ID},
        )
        _cached_jwt = token
        _cached_jwt_expires_at = now + 50 * 60
        return token
    except Exception as e:
        print(f"[apns] JWT generation failed: {e}")
        return None


def send(device_token: str, title: str, body: str,
         custom: dict | None = None, collapse_id: str | None = None) -> bool:
    """Send a push notification to a single device.

    Returns True on success, False on any failure. Tokens that APNs reports as
    dead (410 or BadDeviceToken/Unregistered) are removed from the DB so the
    next fan-out skips them.

    collapse_id: if set, APNs coalesces notifications with the same ID so the
    user sees one summary instead of a flood (useful for rapid inventory edits).
    """
    if not is_configured():
        return False

    token = _get_jwt()
    if not token:
        return False

    # Note: `mutable-content` is intentionally omitted — it only has effect with
    # a UNNotificationServiceExtension in the app bundle, which Butler does not
    # ship. Add it back if a service extension is introduced (e.g. for
    # end-to-end-encrypted payload decryption).
    payload = {
        "aps": {
            "alert": {"title": title, "body": body},
            "sound": "default",
        }
    }
    if custom:
        payload.update(custom)

    url = f"https://{APNS_HOST}/3/device/{device_token}"
    headers = {
        "authorization": f"bearer {token}",
        "apns-topic": APNS_BUNDLE_ID,
        "apns-push-type": "alert",
        "apns-priority": "10",
    }
    if collapse_id:
        headers["apns-collapse-id"] = collapse_id[:64]

    try:
        with httpx.Client(http2=True, timeout=10) as client:
            response = client.post(url, headers=headers, content=json.dumps(payload))
        if response.status_code == 200:
            return True

        try:
            reason = response.json().get("reason", "")
        except Exception:
            reason = response.text[:100]
        print(f"[apns] {response.status_code} {reason} for token {device_token[:16]}...")

        if response.status_code == 410 or reason in ("BadDeviceToken", "Unregistered"):
            _remove_token(device_token)
        return False
    except Exception as e:
        print(f"[apns] send failed: {e}")
        return False


def _remove_token(device_token: str):
    try:
        from .db import get_db
        db = get_db()
        db.execute("DELETE FROM user_devices WHERE device_token = ?", (device_token,))
        db.commit()
    except Exception as e:
        print(f"[apns] failed to remove token: {e}")


def register_device(user_id: str, device_token: str, platform: str = "ios"):
    from .db import get_db
    from datetime import datetime
    now = datetime.now().isoformat()
    db = get_db()
    db.execute("""
        INSERT INTO user_devices (device_token, user_id, platform, created_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(device_token) DO UPDATE SET
            user_id = excluded.user_id,
            platform = excluded.platform,
            last_seen_at = excluded.last_seen_at
    """, (device_token, user_id, platform, now, now))
    db.commit()


def unregister_device(device_token: str):
    from .db import get_db
    db = get_db()
    db.execute("DELETE FROM user_devices WHERE device_token = ?", (device_token,))
    db.commit()


def tokens_for_users(user_ids: list[str]) -> list[tuple[str, str]]:
    """Return [(device_token, user_id), ...] for the given user_ids. Empty list if none."""
    if not user_ids:
        return []
    from .db import get_db
    db = get_db()
    placeholders = ",".join("?" * len(user_ids))
    rows = db.execute(
        f"SELECT device_token, user_id FROM user_devices WHERE user_id IN ({placeholders})",
        user_ids,
    ).fetchall()
    return [(r["device_token"], r["user_id"]) for r in rows]
