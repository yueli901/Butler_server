"""Generate compact JSON metadata from items.csv and shopping.csv.

Metadata files are written to the workspace directory alongside the CSVs.
They are regenerated after every agent run so that each loop iteration
sees the most up-to-date version.

Files produced:
  items_metadata.json
  shopping_metadata.json
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import List, Dict, Any


def _numeric_values(rows: List[Dict[str, str]], col: str) -> List[int]:
    """Extract non-empty numeric values from a column."""
    vals = []
    for r in rows:
        v = r.get(col, "").strip()
        if v:
            try:
                vals.append(int(v))
            except ValueError:
                try:
                    vals.append(int(float(v)))
                except ValueError:
                    pass
    return vals


def _all_by_frequency(rows: List[Dict[str, str]], col: str) -> List[str]:
    """All unique values sorted by descending frequency."""
    counts: Dict[str, int] = {}
    for r in rows:
        v = r.get(col, "").strip()
        if v:
            counts[v] = counts.get(v, 0) + 1
    ranked = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return [v for v, _ in ranked]


def _all_pipe_separated_by_frequency(rows: List[Dict[str, str]], col: str) -> List[str]:
    """All unique values from a pipe-separated column, sorted by descending frequency."""
    counts: Dict[str, int] = {}
    for r in rows:
        raw = r.get(col, "").strip()
        if not raw:
            continue
        for tag in raw.split("|"):
            tag = tag.strip()
            if tag:
                counts[tag] = counts.get(tag, 0) + 1
    ranked = sorted(counts.items(), key=lambda x: x[1], reverse=True)
    return [v for v, _ in ranked]


def _unique_non_empty(rows: List[Dict[str, str]], col: str) -> List[str]:
    """Unique non-empty values from a column, preserving first-seen order."""
    seen = {}
    for r in rows:
        v = r.get(col, "").strip()
        if v and v not in seen:
            seen[v] = True
    return list(seen.keys())


def _date_range(rows: List[Dict[str, str]], col: str) -> Dict[str, Any]:
    """Min, max, NA_count for a date/datetime column."""
    values = []
    na = 0
    for r in rows:
        v = r.get(col, "").strip()
        if v:
            values.append(v)
        else:
            na += 1
    result: Dict[str, Any] = {"NA_count": na}
    if values:
        values.sort()
        result["min"] = values[0]
        result["max"] = values[-1]
    return result


def _first_non_empty(rows: List[Dict[str, str]], col: str) -> str:
    """Return the first non-empty value, or empty string."""
    for r in rows:
        v = r.get(col, "").strip()
        if v:
            return v
    return ""


# ── items.csv metadata ──

def generate_items_metadata(csv_path: Path) -> Dict[str, Any]:
    if not csv_path.exists():
        return {}

    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return {}

    qty_vals = _numeric_values(rows, "quantity")
    lst_vals = _numeric_values(rows, "low_stock_threshold")
    lst_na = sum(1 for r in rows if not r.get("low_stock_threshold", "").strip())

    ua_values = [r.get("updated_at", "").strip() for r in rows if r.get("updated_at", "").strip()]
    ua_values.sort()

    return {
        "name": {"all_unique_item_names": _unique_non_empty(rows, "name")},
        "quantity": {
            "min": min(qty_vals), "max": max(qty_vals),
            "zero_count": sum(1 for v in qty_vals if v == 0),
        } if qty_vals else {},
        "unit": {"all_unique_categories": _all_by_frequency(rows, "unit")},
        "location": {"all_unique_categories": _all_by_frequency(rows, "location")},
        "expiry_date": _date_range(rows, "expiry_date"),
        "low_stock_threshold": {"NA_count": lst_na, "min": min(lst_vals), "max": max(lst_vals)} if lst_vals else {"NA_count": lst_na},
        "category": {"all_unique_categories": _all_by_frequency(rows, "category")},
        "tags": {"all_unique_categories": _all_pipe_separated_by_frequency(rows, "tags")},
        "updated_at": {"min": ua_values[0], "max": ua_values[-1]} if ua_values else {},
        "notes": {"one_example": _first_non_empty(rows, "notes")},
    }


# ── shopping.csv metadata ──

def generate_shopping_metadata(csv_path: Path) -> Dict[str, Any]:
    if not csv_path.exists():
        return {}

    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        return {}

    names = _unique_non_empty(rows, "name")
    sq_vals = _numeric_values(rows, "shopping_qty")
    units = _all_by_frequency(rows, "unit")

    return {
        "name": {"all_unique_item_names": names},
        "shopping_qty": {"min": min(sq_vals), "max": max(sq_vals)} if sq_vals else {},
        "unit": {"all_unique_categories": units},
    }


# ── Write metadata JSON files to workspace ──

def write_metadata_files(workspace: Path):
    """Generate and write metadata JSON files alongside the CSVs."""
    items_meta = generate_items_metadata(workspace / "items.csv")
    shopping_meta = generate_shopping_metadata(workspace / "shopping.csv")

    (workspace / "items_metadata.json").write_text(
        json.dumps(items_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (workspace / "shopping_metadata.json").write_text(
        json.dumps(shopping_meta, ensure_ascii=False, indent=2), encoding="utf-8")


def read_metadata_json(workspace: Path) -> str:
    """Read both metadata JSON files and return as a combined JSON string."""
    items_path = workspace / "items_metadata.json"
    shopping_path = workspace / "shopping_metadata.json"

    items_meta = json.loads(items_path.read_text(encoding="utf-8")) if items_path.exists() else {}
    shopping_meta = json.loads(shopping_path.read_text(encoding="utf-8")) if shopping_path.exists() else {}

    combined = {
        "items_csv": items_meta,
        "shopping_csv": shopping_meta,
    }
    return json.dumps(combined, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    import sys
    ws = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "user_001"
    write_metadata_files(ws)
    print(read_metadata_json(ws))
