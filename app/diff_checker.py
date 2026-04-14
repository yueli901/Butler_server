"""Deterministic CSV diff — compares input/ vs output/ and produces a human-readable report."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import List, Dict, Optional, Tuple


def read_csv_rows(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def rows_to_keyed(rows: List[Dict[str, str]], key: str = "name") -> Dict[str, Dict[str, str]]:
    """Index rows by a key field. Last-write-wins for duplicate keys."""
    return {r[key]: r for r in rows if key in r}


def diff_csv(before_path: Path, after_path: Path, key: str = "name",
             ignore_fields: set | None = None) -> Dict:
    """Compare two CSV files and return structured diff."""
    before_rows = read_csv_rows(before_path)
    after_rows = read_csv_rows(after_path)

    before = rows_to_keyed(before_rows, key)
    after = rows_to_keyed(after_rows, key)
    skip = ignore_fields or set()

    added = []
    removed = []
    modified = []

    # Removed rows
    for k in before:
        if k not in after:
            removed.append({"name": k, "was": before[k]})

    # Added rows
    for k in after:
        if k not in before:
            added.append({"name": k, "now": after[k]})

    # Modified rows
    for k in before:
        if k in after and before[k] != after[k]:
            changes = {}
            for field in before[k]:
                if field in skip:
                    continue
                old_val = before[k].get(field, "")
                new_val = after[k].get(field, "")
                if old_val != new_val:
                    changes[field] = {"was": old_val, "now": new_val}
            if changes:
                modified.append({"name": k, "changes": changes})

    return {
        "file": before_path.name,
        "added": added,
        "removed": removed,
        "modified": modified,
        "has_changes": bool(added or removed or modified),
    }


def diff_run(input_dir: Path, output_dir: Path) -> List[Dict]:
    """Diff all CSVs between input/ and output/ of a run."""
    diffs = []
    for csv_file in sorted(input_dir.glob("*.csv")):
        after = output_dir / csv_file.name
        if after.exists():
            d = diff_csv(csv_file, after)
            if d["has_changes"]:
                diffs.append(d)
    # Check for new CSVs in output that weren't in input
    for csv_file in sorted(output_dir.glob("*.csv")):
        if not (input_dir / csv_file.name).exists():
            after_rows = read_csv_rows(csv_file)
            diffs.append({
                "file": csv_file.name,
                "added": [{"name": r.get("name", "?"), "now": r} for r in after_rows],
                "removed": [],
                "modified": [],
                "has_changes": True,
            })
    return diffs


def format_diff_text(diffs: List[Dict]) -> str:
    """Format diffs as human-readable text (for LLM verify prompt and console output)."""
    if not diffs:
        return "No changes."

    lines = []
    for d in diffs:
        lines.append(f"=== {d['file']} ===")
        for item in d["added"]:
            lines.append(f"  + ADDED: {item['name']} → {item['now']}")
        for item in d["removed"]:
            lines.append(f"  - REMOVED: {item['name']} (was: {item['was']})")
        for item in d["modified"]:
            lines.append(f"  ~ MODIFIED: {item['name']}")
            for field, change in item["changes"].items():
                lines.append(f"      {field}: {change['was']} → {change['now']}")
        lines.append("")

    return "\n".join(lines)
