"""SQLite database for Butler server metadata.

Replaces: users.json, workspaces.json, in-memory _requests, _rate_limits.
Does NOT replace: items.csv, shopping.csv (agent reads/writes these directly).

Usage:
    from app.db import get_db
    db = get_db()
    db.execute("SELECT ...", (...))
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from .config import DATA_DIR

DB_PATH = DATA_DIR / "butler.db"

_local = threading.local()


def get_db() -> sqlite3.Connection:
    """Get a thread-local SQLite connection with WAL mode."""
    if not hasattr(_local, "conn") or _local.conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(DB_PATH), timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        _local.conn = conn
    return _local.conn


def init_db():
    """Create tables if they don't exist."""
    db = get_db()
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        password_salt TEXT NOT NULL,
        token TEXT,
        token_expires_at TEXT,
        verified INTEGER NOT NULL DEFAULT 0,
        verification_code TEXT,
        verification_expires TEXT,
        verify_attempts INTEGER NOT NULL DEFAULT 0,
        verify_locked_until TEXT,
        reset_code TEXT,
        reset_expires TEXT,
        terms_accepted_at TEXT,
        created_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_users_token ON users(token);
    CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

    CREATE TABLE IF NOT EXISTS workspaces (
        workspace_id TEXT PRIMARY KEY,
        name TEXT NOT NULL DEFAULT 'Home',
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        settings_json TEXT NOT NULL DEFAULT '{}'
    );

    CREATE TABLE IF NOT EXISTS workspace_members (
        workspace_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'editor',
        joined_at TEXT NOT NULL,
        PRIMARY KEY (workspace_id, user_id),
        FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS workspace_invites (
        code TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'editor',
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        method TEXT NOT NULL DEFAULT 'qr',
        expires_at TEXT,
        email TEXT,
        used INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS requests (
        request_id TEXT PRIMARY KEY,
        user_id TEXT,
        workspace_id TEXT,
        request_text TEXT,
        language TEXT DEFAULT 'en',
        status TEXT NOT NULL DEFAULT 'queued',
        stage TEXT,
        applied INTEGER,
        summary TEXT,
        message TEXT,
        diff_text TEXT,
        plan_json TEXT,
        changed_files_json TEXT,
        timing_ms REAL,
        created_at TEXT NOT NULL,
        completed_at TEXT
    );

    CREATE INDEX IF NOT EXISTS idx_requests_workspace ON requests(workspace_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS rate_limits (
        key TEXT PRIMARY KEY,
        count INTEGER NOT NULL DEFAULT 0,
        window_start TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS user_devices (
        device_token TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        platform TEXT NOT NULL DEFAULT 'ios',
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_user_devices_user ON user_devices(user_id);
    """)
    db.commit()

    # ── Additive column migrations ──
    # Adding columns after the initial release requires `ALTER TABLE ADD
    # COLUMN` — `CREATE TABLE IF NOT EXISTS` above is a no-op on existing
    # databases and won't introduce new columns. Keep this block idempotent:
    # each column check runs once at startup and is skipped if already
    # present. Add new columns here as the schema evolves.
    _add_column_if_missing(db, "users", "notify_inventory_changes", "INTEGER NOT NULL DEFAULT 1")


def _add_column_if_missing(db: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    """Add a column to an existing table only if it's not already there.

    SQLite has no ADD COLUMN IF NOT EXISTS, so we inspect `PRAGMA table_info`.
    """
    cols = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column in cols:
        return
    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    db.commit()
    print(f"[db] added column {table}.{column}")


def migrate_from_json():
    """One-time migration: import existing users.json and workspaces.json into SQLite."""
    db = get_db()

    # Check if already migrated
    row = db.execute("SELECT COUNT(*) FROM users").fetchone()
    if row[0] > 0:
        return  # Already has data

    # Migrate users
    users_file = DATA_DIR / "users.json"
    if users_file.exists():
        try:
            users = json.loads(users_file.read_text(encoding="utf-8"))
            for email, u in users.items():
                db.execute("""
                    INSERT OR IGNORE INTO users
                    (user_id, email, name, password_hash, password_salt, token,
                     token_expires_at, verified, verification_code, verification_expires,
                     verify_attempts, verify_locked_until, reset_code, reset_expires,
                     terms_accepted_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    u.get("user_id", ""),
                    email,
                    u.get("name", ""),
                    u.get("password_hash", ""),
                    u.get("password_salt", ""),
                    u.get("token"),
                    u.get("token_expires_at"),
                    1 if u.get("verified") else 0,
                    u.get("verification_code"),
                    u.get("verification_expires"),
                    u.get("verify_attempts", 0),
                    u.get("verify_locked_until"),
                    u.get("reset_code"),
                    u.get("reset_expires"),
                    u.get("terms_accepted_at"),
                    u.get("created_at", ""),
                ))
            db.commit()
            print(f"[db] migrated {len(users)} users from JSON")
        except Exception as e:
            print(f"[db] user migration failed: {e}")

    # Migrate workspaces
    ws_file = DATA_DIR / "workspaces.json"
    if ws_file.exists():
        try:
            workspaces = json.loads(ws_file.read_text(encoding="utf-8"))
            for ws_id, ws in workspaces.items():
                settings = ws.get("settings", {})
                db.execute("""
                    INSERT OR IGNORE INTO workspaces
                    (workspace_id, name, created_by, created_at, settings_json)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    ws_id,
                    ws.get("name", "Home"),
                    ws.get("created_by", ""),
                    ws.get("created_at", ""),
                    json.dumps(settings, ensure_ascii=False),
                ))
                for member in ws.get("members", []):
                    db.execute("""
                        INSERT OR IGNORE INTO workspace_members
                        (workspace_id, user_id, role, joined_at)
                        VALUES (?, ?, ?, ?)
                    """, (
                        ws_id,
                        member.get("user_id", ""),
                        member.get("role", "editor"),
                        member.get("joined_at", ""),
                    ))
                for invite in ws.get("invites", []):
                    db.execute("""
                        INSERT OR IGNORE INTO workspace_invites
                        (code, workspace_id, role, created_by, created_at, method, expires_at, email)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        invite.get("code", ""),
                        ws_id,
                        invite.get("role", "editor"),
                        invite.get("created_by", ""),
                        invite.get("created_at", ""),
                        invite.get("method", "qr"),
                        invite.get("expires_at"),
                        invite.get("email"),
                    ))
            db.commit()
            print(f"[db] migrated {len(workspaces)} workspaces from JSON")
        except Exception as e:
            print(f"[db] workspace migration failed: {e}")
