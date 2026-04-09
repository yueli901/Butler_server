"""Snapshot manager — daily backups and restore operations.

Snapshot layout:
  data/<user_id>/snapshots/YYYY-MM-DD/
    items.csv
    shopping.csv

Undo layout (per request):
  runtime/requests/<request_id>/pre_snapshot/
    items.csv
    shopping.csv
"""

from __future__ import annotations

import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List

from .config import DATA_DIR, REQUESTS_DIR


SNAPSHOT_RETENTION_DAYS = 45


# ── Daily snapshots ──

def create_daily_snapshot(user_id: str) -> Path | None:
    """Create today's snapshot for a user. Returns snapshot dir or None if no data."""
    user_dir = DATA_DIR / user_id
    if not user_dir.exists():
        return None

    today = date.today().isoformat()
    snapshot_dir = user_dir / "snapshots" / today

    # Skip if today's snapshot already exists
    if snapshot_dir.exists():
        return snapshot_dir

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    for csv_file in user_dir.glob("*.csv"):
        shutil.copy2(csv_file, snapshot_dir / csv_file.name)

    return snapshot_dir


def cleanup_old_snapshots(user_id: str):
    """Remove snapshots older than SNAPSHOT_RETENTION_DAYS."""
    snapshots_dir = DATA_DIR / user_id / "snapshots"
    if not snapshots_dir.exists():
        return

    cutoff = date.today() - timedelta(days=SNAPSHOT_RETENTION_DAYS)
    for entry in sorted(snapshots_dir.iterdir()):
        if not entry.is_dir():
            continue
        try:
            snap_date = date.fromisoformat(entry.name)
            if snap_date < cutoff:
                shutil.rmtree(entry)
        except ValueError:
            continue


def run_daily_snapshots():
    """Create daily snapshot and cleanup for ALL users."""
    if not DATA_DIR.exists():
        return

    for user_dir in sorted(DATA_DIR.iterdir()):
        if not user_dir.is_dir():
            continue
        user_id = user_dir.name
        create_daily_snapshot(user_id)
        cleanup_old_snapshots(user_id)
        print(f"  [snapshot] {user_id}: daily snapshot done")


# ── List snapshots ──

def list_snapshots(user_id: str) -> List[str]:
    """Return sorted list of available snapshot dates (YYYY-MM-DD) for a user."""
    snapshots_dir = DATA_DIR / user_id / "snapshots"
    if not snapshots_dir.exists():
        return []

    dates = []
    for entry in sorted(snapshots_dir.iterdir()):
        if entry.is_dir():
            try:
                date.fromisoformat(entry.name)
                dates.append(entry.name)
            except ValueError:
                continue
    return sorted(dates, reverse=True)


# ── Restore from daily snapshot ──

def restore_snapshot(user_id: str, snapshot_date: str) -> bool:
    """Restore user workspace from a daily snapshot. Nuclear overwrite."""
    snapshot_dir = DATA_DIR / user_id / "snapshots" / snapshot_date
    if not snapshot_dir.exists():
        return False

    user_dir = DATA_DIR / user_id
    for csv_file in snapshot_dir.glob("*.csv"):
        shutil.copy2(csv_file, user_dir / csv_file.name)

    # Regenerate metadata after restore
    from .csv_metadata import write_metadata_files
    write_metadata_files(user_dir)

    return True


# ── Undo a specific request ──

def undo_request(request_id: str) -> bool:
    """Undo a specific agent request by restoring from its pre_snapshot.

    Finds the request dir, reads user_id from request.json,
    copies pre_snapshot CSVs back to user workspace. Nuclear overwrite.
    """
    import json

    # Find the request directory
    req_dir = _find_request_dir(request_id)
    if not req_dir:
        return False

    pre_snapshot = req_dir / "pre_snapshot"
    if not pre_snapshot.exists():
        return False

    # Read user_id from request.json
    request_json = req_dir / "request.json"
    if not request_json.exists():
        return False

    meta = json.loads(request_json.read_text(encoding="utf-8"))
    user_id = meta.get("user")
    if not user_id:
        return False

    user_dir = DATA_DIR / user_id
    if not user_dir.exists():
        return False

    # Nuclear overwrite
    for csv_file in pre_snapshot.glob("*.csv"):
        shutil.copy2(csv_file, user_dir / csv_file.name)

    # Regenerate metadata after undo
    from .csv_metadata import write_metadata_files
    write_metadata_files(user_dir)

    return True


def _find_request_dir(request_id: str) -> Path | None:
    """Find a request directory by request_id (which is the dir name)."""
    if not REQUESTS_DIR.exists():
        return None

    # request_id is the directory name under runtime/requests/
    req_dir = REQUESTS_DIR / request_id
    if req_dir.exists() and req_dir.is_dir():
        return req_dir

    return None


# ── Auto-tagging ──

def auto_tag_items(user_id: str):
    """Stamp low_stock, expired, near_expiry tags on items.csv based on current data."""
    import csv
    from datetime import timedelta

    items_path = DATA_DIR / user_id / "items.csv"
    if not items_path.exists():
        return

    with open(items_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return

    today = date.today()
    near_expiry_threshold = timedelta(days=3)
    changed = False

    for row in rows:
        qty = int(row.get("quantity", "0") or "0")
        threshold = int(row.get("low_stock_threshold", "0") or "0")

        # Parse existing tags
        raw_tags = row.get("tags", "")
        tags = set(t.strip() for t in raw_tags.split("|") if t.strip()) if raw_tags else set()
        original_tags = tags.copy()

        # Low stock: 0 < qty <= threshold
        if 0 < qty <= threshold:
            tags.add("low_stock")
        else:
            tags.discard("low_stock")

        # Expiry
        expiry_str = row.get("expiry_date", "").strip()
        if expiry_str and qty > 0:
            try:
                expiry = date.fromisoformat(expiry_str)
                if expiry < today:
                    tags.add("expired")
                    tags.discard("near_expiry")
                elif expiry - today <= near_expiry_threshold:
                    tags.add("near_expiry")
                    tags.discard("expired")
                else:
                    tags.discard("expired")
                    tags.discard("near_expiry")
            except ValueError:
                pass
        else:
            tags.discard("expired")
            tags.discard("near_expiry")

        if tags != original_tags:
            row["tags"] = "|".join(sorted(tags)) if tags else ""
            changed = True

    if changed:
        fieldnames = list(rows[0].keys())
        with open(items_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)


def run_daily_maintenance():
    """Run daily snapshots + auto-tagging for ALL users."""
    if not DATA_DIR.exists():
        return

    for user_dir in sorted(DATA_DIR.iterdir()):
        if not user_dir.is_dir() or user_dir.name.startswith("."):
            continue
        user_id = user_dir.name
        if not (user_dir / "items.csv").exists():
            continue
        create_daily_snapshot(user_id)
        cleanup_old_snapshots(user_id)
        auto_tag_items(user_id)
        print(f"  [maintenance] {user_id}: snapshot + auto-tag done")


# ── CLI ──

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "daily":
        run_daily_snapshots()
    elif len(sys.argv) > 2 and sys.argv[1] == "list":
        for d in list_snapshots(sys.argv[2]):
            print(d)
    elif len(sys.argv) > 3 and sys.argv[1] == "restore":
        ok = restore_snapshot(sys.argv[2], sys.argv[3])
        print("Restored" if ok else "Failed")
    else:
        print("Usage:")
        print("  python -m app.snapshot_manager daily")
        print("  python -m app.snapshot_manager list <user_id>")
        print("  python -m app.snapshot_manager restore <user_id> <YYYY-MM-DD>")
