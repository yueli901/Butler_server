"""Main orchestrator — iterative agentic loop.

Pipeline:
  1. Plan → 2. Review plan → 3. Execute loop (step by step) →
  4. Stamp + diff + apply → 5. Compose message

Each request produces audit.json in its request directory for inspection.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import (DATA_DIR, REQUESTS_DIR, DEFAULT_USER, DEFAULT_LANGUAGE,
                         MAX_RETRIES_PER_STEP, MAX_LOOP_ITERATIONS)
from app.agent_interface import (make_plan, review_plan, generate_step_code,
                                  compose_message, _extract_pending_steps)
from app.sandbox_executor import run_in_sandbox, apply_run_to_workspace
from app.diff_checker import diff_run, format_diff_text, read_csv_rows, rows_to_keyed
from app.csv_metadata import write_metadata_files, read_metadata_json
from app.task_models import StopWatch


# ┌──────────────────────────────────────────────────────────────────┐
# │  >>> AUDIT CODE — generates audit.json per request <<<           │
# │  Safe to disable by setting AUDIT_ENABLED = False                │
# └──────────────────────────────────────────────────────────────────┘
AUDIT_ENABLED = True


class AuditTrail:
    """>>> AUDIT CODE <<<"""
    def __init__(self):
        self.events = []

    def log(self, stage: str, data: dict = None):
        """>>> AUDIT CODE <<<"""
        if not AUDIT_ENABLED:
            return
        entry = {"timestamp": datetime.now().isoformat(), "stage": stage}
        if data:
            entry["data"] = data
        self.events.append(entry)

    def save(self, path: Path):
        """>>> AUDIT CODE <<<"""
        if not AUDIT_ENABLED:
            return
        path.write_text(json.dumps(self.events, ensure_ascii=False, indent=2), encoding="utf-8")


def _snapshot_csv(path: Path) -> list[dict] | None:
    """>>> AUDIT CODE — read CSV as list of dicts for audit <<<"""
    if not AUDIT_ENABLED or not path.exists():
        return None
    return read_csv_rows(path)


# ── Request directory management ──

def create_request_dir(user_id: str, request: str, requested_by_user_id: str | None = None,
                       request_id: str | None = None) -> Path:
    rid = request_id or (datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    req_dir = REQUESTS_DIR / rid
    (req_dir / "runs").mkdir(parents=True, exist_ok=True)
    (req_dir / "workspace").mkdir(parents=True, exist_ok=True)
    (req_dir / "request.json").write_text(json.dumps({
        "id": rid, "user": user_id, "request": request,
        "requested_by": requested_by_user_id or "",
        "created": datetime.now().isoformat(),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return req_dir


def init_workspace(req_dir: Path, user_workspace: Path):
    ws = req_dir / "workspace"
    for f in user_workspace.glob("*.csv"):
        shutil.copy2(f, ws / f.name)


def save_plan(req_dir: Path, plan: dict):
    (req_dir / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


def append_log(req_dir: Path, entry: dict):
    with open(req_dir / "log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log_text(req_dir: Path) -> str:
    log_path = req_dir / "log.jsonl"
    if not log_path.exists():
        return ""
    return log_path.read_text(encoding="utf-8").strip()


def load_workspace(user_id: str) -> Path:
    """Load workspace directory. Supports both workspace IDs (ws_xxx) and legacy user IDs."""
    # New-style: workspace in data/workspaces/
    ws = DATA_DIR / "workspaces" / user_id
    if ws.exists():
        return ws
    # Legacy: data/{user_id}
    ws = DATA_DIR / user_id
    if ws.exists():
        return ws
    raise FileNotFoundError(f"Workspace not found: {user_id}")


# ── Workspace locking ──

import fcntl

class WorkspaceLock:
    """File-based lock to prevent concurrent modifications to a workspace.
    Blocks manual sync while agent is running, and vice versa."""

    def __init__(self, workspace_dir: Path):
        self.lock_path = workspace_dir / ".lock"
        self._fd = None

    def __enter__(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._fd = open(self.lock_path, "w")
        fcntl.flock(self._fd, fcntl.LOCK_EX)  # Blocking exclusive lock
        return self

    def __exit__(self, *args):
        if self._fd:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            self._fd.close()
            self._fd = None


# ── Deterministic updated_at ──

def stamp_updated_at(before_dir: Path, after_dir: Path):
    """Stamp updated_at and increment _version on any items.csv rows that changed."""
    items_path = after_dir / "items.csv"
    if not items_path.exists():
        return

    before_rows = read_csv_rows(before_dir / "items.csv") if (before_dir / "items.csv").exists() else []
    after_rows = read_csv_rows(items_path)
    if not after_rows:
        return

    before_keyed = rows_to_keyed(before_rows, "name")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    changed = False

    for row in after_rows:
        name = row.get("name", "")
        if not name:
            continue

        # Ensure _version exists
        if "_version" not in row:
            row["_version"] = "0"

        old = before_keyed.get(name)
        if old is None:
            # New row
            row["updated_at"] = now
            row["_version"] = "1"
            changed = True
        else:
            # Compare all fields except updated_at and _version
            row_changed = False
            for k in row:
                if k in ("updated_at", "_version"):
                    continue
                if row.get(k, "") != old.get(k, ""):
                    row_changed = True
                    break
            if row_changed:
                row["updated_at"] = now
                old_ver = int(old.get("_version", "0") or "0")
                row["_version"] = str(old_ver + 1)
                changed = True
            else:
                # Preserve existing version
                row["_version"] = old.get("_version", "0") or "0"

    if changed:
        import csv
        fieldnames = list(after_rows[0].keys())
        # Ensure _version is in fieldnames
        if "_version" not in fieldnames:
            fieldnames.append("_version")
        with open(items_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(after_rows)


# ── Plan update helpers ──

def _apply_pending_steps(plan: dict, new_pending: list):
    """Replace all remaining pending steps with the new list from the LLM."""
    steps = plan.get("steps", [])
    done_steps = [s for s in steps if s.get("status") == "done"]
    old_pending = [s for s in steps if s.get("status") == "pending"]

    print(f"    [plan update] replacing {len(old_pending)} pending → {len(new_pending)} new")
    for s in new_pending:
        s.setdefault("status", "pending")
        print(f"      + {s.get('id', '?')}: {s.get('description', '')}")

    plan["steps"] = done_steps + new_pending


# ── Main loop ──

def run(request: str, user_id: str = DEFAULT_USER, language: str = DEFAULT_LANGUAGE,
        dry_run: bool = False, on_stage: callable = None,
        requested_by_user_id: str | None = None,
        request_id: str | None = None):
    """Run the agent workflow."""
    audit = AuditTrail()  # >>> AUDIT CODE <<<
    sw = StopWatch()

    print(f"\n{'='*60}")
    print(f"  Request: {request}")
    print(f"  User: {user_id} | Dry run: {dry_run}")
    print(f"{'='*60}\n")

    user_workspace = load_workspace(user_id)
    ws_lock = WorkspaceLock(user_workspace)
    ws_lock.__enter__()
    try:
        return _run_locked(request, user_id, language, dry_run, on_stage,
                           requested_by_user_id, request_id, user_workspace,
                           ws_lock, audit, sw)
    finally:
        ws_lock.__exit__(None, None, None)


def _run_locked(request, user_id, language, dry_run, on_stage,
                requested_by_user_id, request_id, user_workspace,
                ws_lock, audit, sw):
    """Inner agent run — always runs under workspace lock."""
    def _set_stage(stage: str):
        if on_stage:
            on_stage(stage)
        print(f"  [stage] {stage}")

    req_dir = create_request_dir(user_id, request, requested_by_user_id=requested_by_user_id,
                                    request_id=request_id)
    init_workspace(req_dir, user_workspace)
    working_ws = req_dir / "workspace"

    # Save pre-execution snapshot for atomic undo
    pre_snapshot = req_dir / "pre_snapshot"
    pre_snapshot.mkdir(exist_ok=True)
    for f in user_workspace.glob("*.csv"):
        shutil.copy2(f, pre_snapshot / f.name)

    write_metadata_files(working_ws)
    sw.lap("request_dir_created")

    # >>> AUDIT CODE <<<
    audit.log("init", {
        "request": request,
        "user_id": user_id,
        "request_dir": str(req_dir),
        "items_csv": _snapshot_csv(working_ws / "items.csv"),
        "shopping_csv": _snapshot_csv(working_ws / "shopping.csv"),
        "metadata": json.loads(read_metadata_json(working_ws)),
    })

    # ── 1. Plan ──
    _set_stage("planning")
    plan = make_plan(request, working_ws, language)
    sw.lap("plan_created")

    # >>> AUDIT CODE <<<
    audit.log("plan_created", {"plan": plan})

    if plan.get("type") == "noop":
        save_plan(req_dir, plan)
        reason = plan.get("intent", "No action needed")
        append_log(req_dir, {"event": "noop", "reason": reason})
        print(f"  [main] noop — {reason}")

        # >>> AUDIT CODE <<<
        audit.log("noop", {"reason": reason})
        audit.save(req_dir / "audit.json")

        sw.lap("done")
        sw.print_summary()
        return {
            "request": request, "user": user_id,
            "all_steps_done": True, "approved": True,
            "applied": False, "plan": plan, "diff": [],
            "review": {"approved": True, "reason": "noop"},
            "message": reason,
            "timing": sw.summary(), "total_ms": round(sw.elapsed() * 1000, 1),
        }

    # ── 2. Review plan ──
    reviewed = review_plan(request, plan, language)
    sw.lap("plan_reviewed")
    plan_corrected = reviewed != plan
    if plan_corrected:
        print(f"  [review] plan was corrected")
    plan = reviewed
    save_plan(req_dir, plan)

    # >>> AUDIT CODE <<<
    audit.log("plan_reviewed", {"corrected": plan_corrected, "plan": plan})

    print(f"\n  --- PLAN ({len(plan.get('steps', []))} steps) ---")
    for s in plan.get("steps", []):
        print(f"    [{s.get('status','?')}] step {s['id']}: {s['description']}")
    print(f"  --- END PLAN ---\n")

    # ── 3. Execute loop ──
    _set_stage("executing")
    iteration = 0
    while iteration < MAX_LOOP_ITERATIONS:
        iteration += 1

        pending = [s for s in plan.get("steps", []) if s.get("status") == "pending"]
        if not pending:
            break

        step = pending[0]
        step_id = step["id"]
        step_desc = step.get("description", "")
        retry_count = step.get("_retry_count", 0)

        if retry_count > 0:
            _set_stage(f"executing:{step_desc} (retry {retry_count})")
            print(f"\n  ── Step {step_id} (retry {retry_count}): {step_desc} ──")
        else:
            _set_stage(f"executing:{step_desc}")
            print(f"\n  ── Step {step_id}: {step_desc} ──")

        log_text = read_log_text(req_dir)
        payload = generate_step_code(request, plan, step, log_text, working_ws, language)
        sw.lap(f"step_{step_id}_code" + (f"_retry{retry_count}" if retry_count else ""))

        # >>> AUDIT CODE <<<
        audit.log("step_code_generated", {
            "step_id": step_id,
            "retry_count": retry_count,
            "code_length": len(payload.code),
            "code": payload.code,
            "has_pending_steps_update": _extract_pending_steps(payload.raw_response or "") is not None,
            "metadata_at_call": json.loads(read_metadata_json(working_ws)),
            "log_at_call": log_text or "(empty)",
        })

        result = run_in_sandbox(payload.code, working_ws, req_dir, step_id)
        sw.lap(f"step_{step_id}_sandbox" + (f"_retry{retry_count}" if retry_count else ""))

        # Capture stdout
        step_stdout = result.stdout.strip()
        for prefix in ["[sandbox] running agent-generated code\n", "[sandbox] running agent-generated code"]:
            if step_stdout.startswith(prefix):
                step_stdout = step_stdout[len(prefix):].strip()

        if result.status == "success":
            # ── Success ──
            step["status"] = "done"
            step.pop("_retry_count", None)
            run_dir = req_dir / "runs" / f"{step_id:03d}"
            if result.changed_files:
                apply_run_to_workspace(run_dir, working_ws, result.changed_files)
            write_metadata_files(working_ws)

            # Apply plan update only after successful execution
            new_pending = _extract_pending_steps(payload.raw_response or "")
            if new_pending is not None:
                _apply_pending_steps(plan, new_pending)

            print(f"  [step {step_id}] done")
            if step_stdout:
                print(f"  [step {step_id}] stdout: {step_stdout}")

            append_log(req_dir, {
                "event": "step_done", "step_id": step_id,
                "changed_files": result.changed_files,
                "stdout": step_stdout[:500],
            })

            # >>> AUDIT CODE <<<
            audit.log("step_done", {
                "step_id": step_id,
                "changed_files": result.changed_files,
                "stdout": step_stdout[:500],
                "items_csv_after": _snapshot_csv(working_ws / "items.csv"),
                "shopping_csv_after": _snapshot_csv(working_ws / "shopping.csv"),
                "plan_after": json.loads(json.dumps(plan, ensure_ascii=False)),
            })

        elif retry_count < MAX_RETRIES_PER_STEP:
            # ── Failed, retries remaining ──
            step["_retry_count"] = retry_count + 1
            print(f"  [step {step_id}] FAILED (attempt {retry_count + 1}/{MAX_RETRIES_PER_STEP + 1}) — {result.stderr.strip()[:200]}")

            append_log(req_dir, {
                "event": "step_error", "step_id": step_id,
                "attempt": retry_count + 1,
                "stderr": result.stderr.strip()[:500],
                "stdout": step_stdout[:500],
            })

            # >>> AUDIT CODE <<<
            audit.log("step_error", {
                "step_id": step_id,
                "attempt": retry_count + 1,
                "stderr": result.stderr.strip()[:1000],
                "stdout": step_stdout[:500],
            })

        else:
            # ── Failed, no retries left ──
            step["status"] = "failed"
            step.pop("_retry_count", None)
            print(f"  [step {step_id}] FAILED (all {MAX_RETRIES_PER_STEP + 1} attempts exhausted)")

            append_log(req_dir, {
                "event": "step_failed", "step_id": step_id,
                "stderr": result.stderr.strip()[:500],
                "stdout": step_stdout[:500],
            })

            # >>> AUDIT CODE <<<
            audit.log("step_failed", {
                "step_id": step_id,
                "stderr": result.stderr.strip()[:1000],
                "stdout": step_stdout[:500],
            })

        save_plan(req_dir, plan)

    sw.lap("loop_done")

    all_done = all(s.get("status") == "done" for s in plan.get("steps", []))
    diffs = []
    diff_text = ""

    # ── 4. Post-loop: stamp, diff, apply — only if all steps done ──
    if all_done:
        _set_stage("reviewing")
        stamp_updated_at(user_workspace, working_ws)
        diffs = diff_run(user_workspace, working_ws)
        diff_text = format_diff_text(diffs)
        sw.lap("diff_computed")

        print(f"\n  --- AGGREGATE DIFF ---")
        print(diff_text if diff_text.strip() else "  (no changes)")
        print(f"  --- END DIFF ---")

        (req_dir / "final_diff.json").write_text(
            json.dumps(diffs, ensure_ascii=False, indent=2), encoding="utf-8")

        if not dry_run and diffs:
            for f in working_ws.glob("*.csv"):
                shutil.copy2(f, user_workspace / f.name)
            write_metadata_files(user_workspace)
            print(f"\n  [main] changes applied to {user_id} workspace")
        elif dry_run:
            print(f"\n  [main] dry run — no changes applied")

        # >>> AUDIT CODE <<<
        audit.log("applied", {
            "all_done": True,
            "dry_run": dry_run,
            "diffs": diffs,
            "diff_text": diff_text,
            "final_items_csv": _snapshot_csv(user_workspace / "items.csv"),
            "final_shopping_csv": _snapshot_csv(user_workspace / "shopping.csv"),
        })
    else:
        print(f"\n  [main] NOT applied — steps failed")

        # >>> AUDIT CODE <<<
        audit.log("not_applied", {
            "all_done": False,
            "plan": json.loads(json.dumps(plan, ensure_ascii=False)),
        })

    sw.lap("done")

    # ── 5. Compose user-facing message — ALWAYS runs ──
    _set_stage("composing")
    log_text = read_log_text(req_dir)
    message = compose_message(request, diff_text, log_text, language)
    sw.lap("message_composed")
    print(f"\n  [message] {message}")

    # >>> AUDIT CODE <<<
    audit.log("compose_message", {
        "diff_text_input": diff_text or "(no changes)",
        "log_text_input": log_text,
        "message_output": message,
    })

    final_result = {
        "request": request, "user": user_id,
        "all_steps_done": all_done,
        "applied": all_done and not dry_run and bool(diffs),
        "plan": plan, "diff": diffs,
        "message": message,
        "timing": sw.summary(), "total_ms": round(sw.elapsed() * 1000, 1),
    }
    (req_dir / "result.json").write_text(
        json.dumps(final_result, ensure_ascii=False, indent=2), encoding="utf-8")

    # >>> AUDIT CODE <<<
    audit.log("final_result", {
        "all_steps_done": all_done,
        "applied": final_result["applied"],
        "message": message,
        "total_ms": final_result["total_ms"],
    })
    audit.save(req_dir / "audit.json")

    sw.print_summary()
    return final_result


def main():
    parser = argparse.ArgumentParser(description="Butler agent workflow")
    parser.add_argument("--request", "-r", required=True)
    parser.add_argument("--user", "-u", default=DEFAULT_USER)
    parser.add_argument("--language", "-l", default=DEFAULT_LANGUAGE)
    parser.add_argument("--dry-run", "-d", action="store_true")
    args = parser.parse_args()
    run(args.request, args.user, args.language, args.dry_run)


if __name__ == "__main__":
    main()
