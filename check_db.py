"""Diagnostic + manual migration for SQLite. Run from main_server/."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.db import init_db, get_db, migrate_from_json, DB_PATH
from app.config import DATA_DIR

print(f"DB path: {DB_PATH}")
print(f"DB exists: {DB_PATH.exists()}")
print(f"DATA_DIR: {DATA_DIR}")

users_json = DATA_DIR / "users.json"
ws_json = DATA_DIR / "workspaces.json"
print(f"users.json exists: {users_json.exists()}")
print(f"workspaces.json exists: {ws_json.exists()}")

if users_json.exists():
    try:
        users = json.loads(users_json.read_text(encoding="utf-8"))
        print(f"users.json has {len(users)} users:")
        for email in users.keys():
            print(f"  - {email}")
    except Exception as e:
        print(f"users.json parse error: {e}")

print("\n--- Initializing DB ---")
init_db()

db = get_db()
user_count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
ws_count = db.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
print(f"Users in DB: {user_count}")
print(f"Workspaces in DB: {ws_count}")

if user_count == 0 and users_json.exists():
    print("\n--- Forcing migration ---")
    migrate_from_json()
    user_count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    ws_count = db.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]
    print(f"After migration — Users: {user_count}, Workspaces: {ws_count}")

if user_count > 0:
    print("\n--- Users in DB ---")
    for row in db.execute("SELECT email, user_id, verified, token IS NOT NULL as has_token FROM users").fetchall():
        print(f"  {row['email']} | id={row['user_id']} | verified={row['verified']} | has_token={row['has_token']}")
