"""Snapshot manager — daily backups and restore operations.

Snapshot layout:
  data/workspaces/<workspace_id>/snapshots/YYYY-MM-DD/
    items.csv
    shopping.csv

Undo layout (per request):
  runtime/requests/<request_id>/pre_snapshot/
    items.csv
    shopping.csv
"""

from __future__ import annotations

import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import List

from .config import DATA_DIR, REQUESTS_DIR


SNAPSHOT_RETENTION_DAYS = 45


# ── Workspace path helpers ──

def _resolve_workspace_dir(workspace_ref: str) -> Path:
    """Resolve a workspace reference to an on-disk directory.

    Supported refs:
    - "ws_xxx"                  -> data/workspaces/ws_xxx (preferred)
    - "workspaces/ws_xxx"       -> data/workspaces/ws_xxx
    - legacy "user_xxx"         -> data/user_xxx
    """
    ref = (workspace_ref or "").strip()
    if not ref:
        return DATA_DIR / ref

    candidates: list[Path] = []
    if "/" in ref:
        candidates.append(DATA_DIR / ref)
    candidates.append(DATA_DIR / "workspaces" / ref)
    candidates.append(DATA_DIR / ref)

    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def _iter_managed_workspace_refs() -> list[str]:
    """List all managed workspace refs for daily maintenance."""
    refs: list[str] = []
    if not DATA_DIR.exists():
        return refs

    # New-style shared workspaces: data/workspaces/<workspace_id>/
    ws_root = DATA_DIR / "workspaces"
    if ws_root.exists():
        for ws_dir in sorted(ws_root.iterdir()):
            if not ws_dir.is_dir() or ws_dir.name.startswith("."):
                continue
            if not (ws_dir / "items.csv").exists():
                continue
            refs.append(f"workspaces/{ws_dir.name}")

    # Legacy per-user workspaces: data/<user_id>/
    for d in sorted(DATA_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        if d.name == "workspaces":
            continue
        if not (d / "items.csv").exists():
            continue
        refs.append(d.name)

    return refs


# ── Daily snapshots ──

def create_daily_snapshot(workspace_ref: str) -> Path | None:
    """Create today's snapshot for a workspace ref. Returns snapshot dir or None if no data."""
    workspace_dir = _resolve_workspace_dir(workspace_ref)
    if not workspace_dir.exists():
        return None

    today = date.today().isoformat()
    snapshot_dir = workspace_dir / "snapshots" / today

    # Skip if today's snapshot already exists
    if snapshot_dir.exists():
        return snapshot_dir

    snapshot_dir.mkdir(parents=True, exist_ok=True)
    for csv_file in workspace_dir.glob("*.csv"):
        shutil.copy2(csv_file, snapshot_dir / csv_file.name)

    return snapshot_dir


def cleanup_old_snapshots(workspace_ref: str):
    """Remove snapshots older than SNAPSHOT_RETENTION_DAYS."""
    snapshots_dir = _resolve_workspace_dir(workspace_ref) / "snapshots"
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
    """Create daily snapshot and cleanup for all managed workspaces."""
    for workspace_ref in _iter_managed_workspace_refs():
        create_daily_snapshot(workspace_ref)
        cleanup_old_snapshots(workspace_ref)
        print(f"  [snapshot] {workspace_ref}: daily snapshot done")


# ── List snapshots ──

def list_snapshots(workspace_ref: str) -> List[str]:
    """Return sorted list of available snapshot dates (YYYY-MM-DD) for a workspace ref."""
    snapshots_dir = _resolve_workspace_dir(workspace_ref) / "snapshots"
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

def restore_snapshot(workspace_ref: str, snapshot_date: str) -> bool:
    """Restore workspace from a daily snapshot. Nuclear overwrite."""
    workspace_dir = _resolve_workspace_dir(workspace_ref)
    snapshot_dir = workspace_dir / "snapshots" / snapshot_date
    if not snapshot_dir.exists():
        return False

    for csv_file in snapshot_dir.glob("*.csv"):
        shutil.copy2(csv_file, workspace_dir / csv_file.name)

    # Regenerate metadata after restore
    from .csv_metadata import write_metadata_files
    write_metadata_files(workspace_dir)

    return True


# ── Undo a specific request (diff-based) ──

def undo_request(request_id: str) -> bool:
    """Undo a specific request by applying reverse diffs.

    Uses final_diff.json (row-level diffs) to surgically reverse the changes
    made by this request. This allows undoing ANY request, not just the last one.

    For each file in the diff:
    - added rows → remove them (by name key)
    - removed rows → re-add them
    - modified rows → restore old values (only if current value still matches the "new" value)

    Falls back to pre_snapshot nuclear restore if no diff is available (legacy requests).
    """
    import csv as csvmod
    import json

    req_dir = _find_request_dir(request_id)
    if not req_dir:
        return False

    request_json = req_dir / "request.json"
    if not request_json.exists():
        return False

    meta = json.loads(request_json.read_text(encoding="utf-8"))
    user_id = meta.get("user")
    if not user_id:
        return False

    workspace_dir = _resolve_workspace_dir(user_id)
    if not workspace_dir.exists():
        return False

    # Try diff-based undo first
    diff_path = req_dir / "final_diff.json"
    if diff_path.exists():
        try:
            diffs = json.loads(diff_path.read_text(encoding="utf-8"))
            if not diffs:
                return False

            from .main import WorkspaceLock
            with WorkspaceLock(workspace_dir):
                _apply_reverse_diffs(workspace_dir, diffs)

            from .csv_metadata import write_metadata_files
            write_metadata_files(workspace_dir)

            # Mark as undone
            meta["undone"] = True
            request_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return True
        except Exception as e:
            print(f"[undo] diff-based undo failed for {request_id}: {e}")

    # Fallback: nuclear snapshot restore (legacy requests)
    pre_snapshot = req_dir / "pre_snapshot"
    if not pre_snapshot.exists():
        return False

    for csv_file in pre_snapshot.glob("*.csv"):
        shutil.copy2(csv_file, workspace_dir / csv_file.name)

    from .csv_metadata import write_metadata_files
    write_metadata_files(workspace_dir)

    meta["undone"] = True
    request_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def redo_request(request_id: str) -> bool:
    """Redo a previously undone request by re-applying the original diffs."""
    import json

    req_dir = _find_request_dir(request_id)
    if not req_dir:
        return False

    request_json = req_dir / "request.json"
    if not request_json.exists():
        return False

    meta = json.loads(request_json.read_text(encoding="utf-8"))
    if not meta.get("undone"):
        return False  # Not undone — nothing to redo

    user_id = meta.get("user")
    if not user_id:
        return False

    workspace_dir = _resolve_workspace_dir(user_id)
    if not workspace_dir.exists():
        return False

    diff_path = req_dir / "final_diff.json"
    if not diff_path.exists():
        return False

    try:
        diffs = json.loads(diff_path.read_text(encoding="utf-8"))
        if not diffs:
            return False

        from .main import WorkspaceLock
        with WorkspaceLock(workspace_dir):
            _apply_forward_diffs(workspace_dir, diffs)

        from .csv_metadata import write_metadata_files
        write_metadata_files(workspace_dir)

        meta["undone"] = False
        request_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        print(f"[redo] failed for {request_id}: {e}")
        return False


def _apply_reverse_diffs(workspace_dir: Path, diffs: list):
    """Apply reverse diffs to workspace CSV files.

    For each diff entry (per CSV file):
    - Reverse 'added': remove rows that were added
    - Reverse 'removed': re-add rows that were removed
    - Reverse 'modified': restore old values for modified fields
    """
    import csv as csvmod

    for diff in diffs:
        filename = diff.get("file", "")
        if not filename:
            continue

        csv_path = workspace_dir / filename
        if not csv_path.exists():
            # If file doesn't exist but we need to re-add removed rows, create it
            if diff.get("removed"):
                rows_to_add = [item["was"] for item in diff["removed"]]
                if rows_to_add:
                    fieldnames = list(rows_to_add[0].keys())
                    with open(csv_path, "w", newline="", encoding="utf-8") as f:
                        w = csvmod.DictWriter(f, fieldnames=fieldnames)
                        w.writeheader()
                        w.writerows(rows_to_add)
            continue

        # Read current rows
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csvmod.DictReader(f))

        rows_by_name = {r.get("name", ""): r for r in rows if r.get("name")}

        # 1. Reverse 'added' → remove if unmodified, soft-delete if modified since
        for item in diff.get("added", []):
            name = item.get("name", "")
            if name not in rows_by_name:
                continue
            original_row = item.get("now", {})
            current_row = rows_by_name[name]
            # Check if the row was modified after it was added
            data_fields = {k: v for k, v in current_row.items() if k not in ("_version", "updated_at")}
            orig_fields = {k: v for k, v in original_row.items() if k not in ("_version", "updated_at")}
            if data_fields == orig_fields:
                # Unmodified — safe to hard-delete
                del rows_by_name[name]
            else:
                # Modified since — soft-delete (set qty=0) to preserve other changes
                current_row["quantity"] = "0"
                if "shopping_qty" in current_row:
                    current_row["shopping_qty"] = "0"

        # 2. Reverse 'removed' → re-add these rows
        for item in diff.get("removed", []):
            name = item.get("name", "")
            old_row = item.get("was", {})
            if name and old_row:
                rows_by_name[name] = old_row

        # 3. Reverse 'modified' → restore old field values
        for item in diff.get("modified", []):
            name = item.get("name", "")
            changes = item.get("changes", {})
            if name not in rows_by_name:
                continue
            row = rows_by_name[name]
            for field, change in changes.items():
                expected_new = change.get("now", "")
                old_value = change.get("was", "")
                # Only restore if current value matches what the agent set
                # (i.e., no other request modified this field since)
                current = row.get(field, "")
                if current == expected_new:
                    row[field] = old_value
                # If current != expected, another change happened after — skip (preserve newer)

        # Write back
        final_rows = list(rows_by_name.values())
        if final_rows:
            fieldnames = list(final_rows[0].keys())
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csvmod.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                w.writerows(final_rows)
        else:
            # All rows removed — write empty CSV with headers
            with open(csv_path, encoding="utf-8") as f:
                reader = csvmod.reader(f)
                headers = next(reader, [])
            if headers:
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    w = csvmod.writer(f)
                    w.writerow(headers)


def _apply_forward_diffs(workspace_dir: Path, diffs: list):
    """Re-apply original diffs to workspace CSV files (redo).

    Inverse of _apply_reverse_diffs:
    - 'added' rows → add them back
    - 'removed' rows → remove them again
    - 'modified' rows → set fields to "now" values (if current matches "was")
    """
    import csv as csvmod

    for diff in diffs:
        filename = diff.get("file", "")
        if not filename:
            continue

        csv_path = workspace_dir / filename
        if not csv_path.exists():
            # Create file with added rows
            rows_to_add = [item.get("now", {}) for item in diff.get("added", [])]
            if rows_to_add:
                fieldnames = list(rows_to_add[0].keys())
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    w = csvmod.DictWriter(f, fieldnames=fieldnames)
                    w.writeheader()
                    w.writerows(rows_to_add)
            continue

        with open(csv_path, encoding="utf-8") as f:
            rows = list(csvmod.DictReader(f))

        rows_by_name = {r.get("name", ""): r for r in rows if r.get("name")}

        # 1. Re-add 'added' rows
        for item in diff.get("added", []):
            name = item.get("name", "")
            new_row = item.get("now", {})
            if name and new_row:
                rows_by_name[name] = new_row

        # 2. Re-remove 'removed' rows
        for item in diff.get("removed", []):
            name = item.get("name", "")
            if name in rows_by_name:
                del rows_by_name[name]

        # 3. Re-apply 'modified' fields
        for item in diff.get("modified", []):
            name = item.get("name", "")
            changes = item.get("changes", {})
            if name not in rows_by_name:
                continue
            row = rows_by_name[name]
            for field, change in changes.items():
                expected_old = change.get("was", "")
                new_value = change.get("now", "")
                current = row.get(field, "")
                if current == expected_old:
                    row[field] = new_value

        # Write back
        final_rows = list(rows_by_name.values())
        if final_rows:
            fieldnames = list(final_rows[0].keys())
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csvmod.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                w.writerows(final_rows)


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

def auto_tag_items(workspace_ref: str):
    """Stamp low_stock, expired, near_expiry tags on items.csv based on current data."""
    import csv
    from datetime import timedelta

    items_path = _resolve_workspace_dir(workspace_ref) / "items.csv"
    if not items_path.exists():
        return

    with open(items_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return

    today = date.today()
    near_expiry_threshold = timedelta(days=3)
    changed = False

    def _safe_int(val: str) -> int:
        try:
            return int(float(val)) if val else 0
        except (ValueError, TypeError):
            return 0

    for row in rows:
        qty = _safe_int(row.get("quantity", "0"))
        threshold = _safe_int(row.get("low_stock_threshold", "0"))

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
    """Run daily snapshots + auto-tagging for all managed workspaces."""
    for workspace_ref in _iter_managed_workspace_refs():
        create_daily_snapshot(workspace_ref)
        cleanup_old_snapshots(workspace_ref)
        auto_tag_items(workspace_ref)
        print(f"  [maintenance] {workspace_ref}: snapshot + auto-tag done")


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
        print("  python -m app.snapshot_manager list <workspace_ref>")
        print("  python -m app.snapshot_manager restore <workspace_ref> <YYYY-MM-DD>")
