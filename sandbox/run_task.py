"""Sandbox entry script.

Two modes:
  1. Agent code mode: if /sandbox/input/task.py exists, execute it with cwd=/sandbox/input
     (the agent-generated script reads CSVs and writes result.json itself).
  2. Built-in task mode: read /sandbox/input/input.json, run a predefined task.

All outputs go to /sandbox/output/.
"""

import csv
import json
import os
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

INPUT_DIR = Path("/sandbox/input")
OUTPUT_DIR = Path("/sandbox/output")


def write_result(result: dict):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIR / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def run_agent_code():
    """Execute agent-generated task.py. CSVs are already in INPUT_DIR."""
    task_path = INPUT_DIR / "task.py"
    code = task_path.read_text(encoding="utf-8")

    # Agent code expects CSVs in cwd and writes result.json + updated CSVs to cwd.
    # We run with cwd=OUTPUT_DIR so writes land there.
    # First copy all CSVs from input to output so the script can read+write them.
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for f in INPUT_DIR.glob("*.csv"):
        (OUTPUT_DIR / f.name).write_bytes(f.read_bytes())

    # Execute with cwd = OUTPUT_DIR
    saved_cwd = os.getcwd()
    os.chdir(OUTPUT_DIR)
    try:
        exec(compile(code, "task.py", "exec"), {"__name__": "__main__", "__file__": "task.py"})
    finally:
        os.chdir(saved_cwd)


# ── Built-in tasks ──

def task_low_stock_check():
    items_path = INPUT_DIR / "items.csv"
    if not items_path.exists():
        return {
            "status": "error",
            "summary": "items.csv not found",
            "items": [],
            "logs": ["items.csv missing from input"],
            "error": "items.csv not found",
        }

    with open(items_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    today = date.today().isoformat()
    low = []
    logs = [f"loaded {len(rows)} items", f"today={today}"]

    for r in rows:
        qty = int(r.get("quantity", 0))
        threshold = int(r.get("low_stock_threshold") or r.get("min_threshold") or 0)
        if qty <= threshold:
            low.append({
                "name": r["name"],
                "quantity": qty,
                "threshold": threshold,
                "location": r.get("location", ""),
            })

    logs.append(f"found {len(low)} low-stock items")

    return {
        "status": "success",
        "summary": f"{len(low)} items at or below threshold",
        "items": low,
        "logs": logs,
        "error": None,
    }


BUILTIN_TASKS = {
    "low_stock_check": task_low_stock_check,
}


def run_builtin_task():
    input_json_path = INPUT_DIR / "input.json"
    if not input_json_path.exists():
        write_result({"status": "error", "summary": "no input.json or task.py found", "error": "missing input"})
        return

    config = json.loads(input_json_path.read_text(encoding="utf-8"))
    task_type = config.get("task_type", "")

    handler = BUILTIN_TASKS.get(task_type)
    if not handler:
        write_result({
            "status": "error",
            "summary": f"unknown task_type: {task_type}",
            "error": f"no handler for '{task_type}'",
        })
        return

    result = handler()
    write_result(result)
    print(result.get("summary", ""))


def main():
    try:
        if (INPUT_DIR / "task.py").exists():
            print("[sandbox] running agent-generated code")
            run_agent_code()
        else:
            print("[sandbox] running built-in task")
            run_builtin_task()
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        write_result({
            "status": "error",
            "summary": "task execution failed",
            "error": tb,
        })
        sys.exit(1)


if __name__ == "__main__":
    main()
