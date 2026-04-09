"""Sandbox executor — runs code inside Docker, scoped to a request's run directory."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

from .config import DOCKER_IMAGE
from .task_models import RunResult


def create_run_dir(request_dir: Path, step_id: int) -> Path:
    """Create a run directory for a specific step under the request dir."""
    run_dir = request_dir / "runs" / f"{step_id:03d}"
    (run_dir / "input").mkdir(parents=True, exist_ok=True)
    output_dir = run_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    # Make output writable by sandbox user (runs as non-root in Docker)
    import os
    os.chmod(output_dir, 0o777)
    return run_dir


def stage_inputs(workspace: Path, run_dir: Path, code: str):
    """Copy workspace CSVs into input/ and write task.py."""
    input_dir = run_dir / "input"
    for csv_file in workspace.glob("*.csv"):
        shutil.copy2(csv_file, input_dir / csv_file.name)
    (input_dir / "task.py").write_text(code, encoding="utf-8")


def snapshot_csvs(directory: Path) -> dict:
    return {f.name: f.read_text(encoding="utf-8") for f in directory.glob("*.csv")}


def detect_changes(before: dict, directory: Path) -> List[str]:
    changed = []
    for f in directory.glob("*.csv"):
        if before.get(f.name) != f.read_text(encoding="utf-8"):
            changed.append(f.name)
    return changed


def run_in_sandbox(code: str, workspace: Path, request_dir: Path, step_id: int) -> RunResult:
    """Run code in Docker sandbox for a given step."""
    run_dir = create_run_dir(request_dir, step_id)
    input_dir = run_dir / "input"
    output_dir = run_dir / "output"

    stage_inputs(workspace, run_dir, code)
    before = snapshot_csvs(input_dir)

    cmd = [
        "docker", "run", "--rm",
        "--network", "none",
        "-v", f"{input_dir}:/sandbox/input:ro",
        "-v", f"{output_dir}:/sandbox/output",
        DOCKER_IMAGE,
    ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    changed = detect_changes(before, output_dir)

    return RunResult(
        status="success" if proc.returncode == 0 else "error",
        stdout=proc.stdout,
        stderr=proc.stderr,
        changed_files=changed,
        code=code,
    )


KNOWN_CSVS = {"items.csv", "shopping.csv"}

def apply_run_to_workspace(run_dir: Path, workspace: Path, changed_files: List[str]):
    """Copy changed CSVs from a run's output/ back to workspace (working copy)."""
    output_dir = run_dir / "output"
    for fname in changed_files:
        if fname not in KNOWN_CSVS:
            continue
        src = output_dir / fname
        if src.exists():
            shutil.copy2(src, workspace / fname)
