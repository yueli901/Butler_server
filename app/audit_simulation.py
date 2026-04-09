"""
# ┌──────────────────────────────────────────────────────────────────┐
# │  AUDIT SIMULATION — mocks LLM + sandbox to test orchestrator    │
# │  Run: python app/audit_simulation.py                            │
# │  Output: main_server/AUDIT_LOG.md                               │
# │                                                                  │
# │  >>> AUDIT CODE — safe to comment out for production <<<         │
# └──────────────────────────────────────────────────────────────────┘
"""

from __future__ import annotations

import csv
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import DATA_DIR, REQUESTS_DIR
from app.task_models import CodePayload, RunResult

BASE_DIR = Path(__file__).resolve().parent.parent
AUDIT_LOG = BASE_DIR / "AUDIT_LOG.md"

# ── Test data ──

TEST_USER = "audit_test_user"
TEST_REQUEST = "买回来了鸡蛋24个和牛肉1000克，同时把购物清单里的咖啡滤纸删掉"

# ── Mock LLM responses (deterministic) ──

MOCK_PLAN = {
    "type": "execute",
    "intent": "Add 24 eggs and 1000g beef to inventory, remove coffee filters from shopping list",
    "steps": [
        {"id": 1, "description": "Add 24 to 鸡蛋 quantity in items.csv (current qty 3 → 27)", "status": "pending"},
        {"id": 2, "description": "Add 1000 to 牛肉 quantity in items.csv (current qty 0 → 1000)", "status": "pending"},
        {"id": 3, "description": "Remove the row for 咖啡滤纸 from shopping.csv", "status": "pending"},
    ]
}

MOCK_REVIEW = "APPROVED"

MOCK_STEP_CODES = {
    1: '''import csv

rows = []
with open("items.csv", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    fieldnames = reader.fieldnames
    for row in reader:
        if row["name"] == "鸡蛋":
            old_qty = int(row["quantity"])
            row["quantity"] = str(old_qty + 24)
            print(f"鸡蛋: {old_qty} → {row['quantity']}")
        rows.append(row)

with open("items.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)
''',
    2: '''import csv

rows = []
with open("items.csv", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    fieldnames = reader.fieldnames
    for row in reader:
        if row["name"] == "牛肉":
            old_qty = int(row["quantity"])
            row["quantity"] = str(old_qty + 1000)
            print(f"牛肉: {old_qty} → {row['quantity']}")
        rows.append(row)

with open("items.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)
''',
    3: '''import csv

rows = []
removed = False
with open("shopping.csv", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    fieldnames = reader.fieldnames
    for row in reader:
        if row["name"] == "咖啡滤纸":
            removed = True
            continue
        rows.append(row)

if removed:
    print("已从购物清单删除咖啡滤纸")
else:
    print("咖啡滤纸不在购物清单中")

with open("shopping.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)
''',
}

MOCK_COMPOSE = "已添加鸡蛋24个（现共27个）和牛肉1000克到库存，咖啡滤纸已从购物清单删除。"

# ── Audit logger ──

audit_lines: list[str] = []


def audit(header: str, content: str = ""):
    """>>> AUDIT CODE <<<"""
    audit_lines.append(f"\n### {header}\n")
    if content:
        audit_lines.append(content + "\n")


def audit_file(label: str, path: Path):
    """>>> AUDIT CODE <<<"""
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        audit_lines.append(f"\n**{label}** (`{path.name}`):\n```\n{text}\n```\n")
    else:
        audit_lines.append(f"\n**{label}** (`{path.name}`): *does not exist*\n")


def audit_dir(label: str, dir_path: Path):
    """>>> AUDIT CODE <<<"""
    if dir_path.exists():
        files = sorted(f.name for f in dir_path.iterdir())
        audit_lines.append(f"\n**{label}** contents: `{', '.join(files) or '(empty)'}`\n")
    else:
        audit_lines.append(f"\n**{label}**: *does not exist*\n")


# ── Mock functions ──

call_counter = {"llm": 0}


def mock_call_llm(messages):
    """>>> AUDIT CODE — mock LLM <<<"""
    call_counter["llm"] += 1
    call_num = call_counter["llm"]

    # Log what would be sent to LLM
    audit(f"LLM Call #{call_num}")
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        # Truncate long content for readability
        if len(content) > 800:
            shown = content[:400] + f"\n... ({len(content)} chars total) ...\n" + content[-200:]
        else:
            shown = content
        audit_lines.append(f"\n**{role}** message:\n```\n{shown}\n```\n")

    # Determine which response to return
    system = messages[0]["content"] if messages else ""
    user = messages[-1]["content"] if messages else ""

    if "decompose the request" in system:
        # Call 1: make_plan
        response = json.dumps(MOCK_PLAN, ensure_ascii=False, indent=2)
        audit_lines.append(f"\n**Mock response** (plan):\n```json\n{response}\n```\n")
        return f"```json\n{response}\n```"

    elif "Review this plan" in user:
        # Call 2: review_plan
        audit_lines.append(f"\n**Mock response**: `APPROVED`\n")
        return MOCK_REVIEW

    elif "executing ONE step" in system or "This task block is looped" in system:
        # Call 3: generate_step_code — find which step
        for step_id, code in MOCK_STEP_CODES.items():
            if f'"id": {step_id}' in system and f'"status": "pending"' in system:
                # Check if this step_id is the CURRENT step
                import re
                current_step_match = re.search(r'CURRENT STEP:\s*\{[^}]*"id":\s*' + str(step_id), system)
                if current_step_match:
                    response = f"```python\n{code}\n```"
                    audit_lines.append(f"\n**Mock response** (code for step {step_id}):\n```python\n{code[:200]}...\n```\n")
                    return response
        # Fallback
        audit_lines.append(f"\n**Mock response**: fallback empty code\n")
        return '```python\nprint("no-op")\n```'

    elif "compose" in user.lower() or "summarise" in user.lower():
        # Call 4: compose_message
        audit_lines.append(f"\n**Mock response** (compose): `{MOCK_COMPOSE}`\n")
        return MOCK_COMPOSE

    audit_lines.append(f"\n**Mock response**: UNMATCHED — returning empty\n")
    return '{"type": "noop", "intent": "unmatched", "steps": []}'


def mock_run_in_sandbox(code, workspace, request_dir, step_id):
    """>>> AUDIT CODE — mock sandbox: actually execute the code locally <<<"""
    import os
    import tempfile

    audit(f"Sandbox Execution — Step {step_id}")
    audit_lines.append(f"\nCode length: {len(code)} chars\n")

    # Create a temp output dir mimicking sandbox behavior
    run_dir = request_dir / "runs" / f"{step_id:03d}"
    (run_dir / "input").mkdir(parents=True, exist_ok=True)
    (run_dir / "output").mkdir(parents=True, exist_ok=True)

    input_dir = run_dir / "input"
    output_dir = run_dir / "output"

    # Stage inputs (copy workspace CSVs to input and output)
    for csv_file in workspace.glob("*.csv"):
        shutil.copy2(csv_file, input_dir / csv_file.name)
        shutil.copy2(csv_file, output_dir / csv_file.name)

    # Write task.py
    (input_dir / "task.py").write_text(code, encoding="utf-8")

    # Execute with cwd = output_dir
    import subprocess
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, cwd=str(output_dir), timeout=30
    )

    audit_lines.append(f"\nExit code: `{proc.returncode}`\n")
    if proc.stdout.strip():
        audit_lines.append(f"\nStdout:\n```\n{proc.stdout.strip()}\n```\n")
    if proc.stderr.strip():
        audit_lines.append(f"\nStderr:\n```\n{proc.stderr.strip()}\n```\n")

    # Detect changes
    changed = []
    for f in output_dir.glob("*.csv"):
        input_f = input_dir / f.name
        if input_f.exists():
            if f.read_text(encoding="utf-8") != input_f.read_text(encoding="utf-8"):
                changed.append(f.name)
        else:
            changed.append(f.name)

    audit_lines.append(f"\nChanged files: `{changed or 'none'}`\n")

    return RunResult(
        status="success" if proc.returncode == 0 else "error",
        stdout=proc.stdout,
        stderr=proc.stderr,
        changed_files=changed,
        code=code,
    )


# ── Setup test data ──

def setup_test_data():
    """>>> AUDIT CODE <<<"""
    user_dir = DATA_DIR / TEST_USER
    user_dir.mkdir(parents=True, exist_ok=True)

    # items.csv
    items = [
        {"name": "鸡蛋", "quantity": "3", "unit": "个", "location": "冰箱", "expiry_date": "2026-04-12",
         "low_stock_threshold": "6", "category": "生鲜", "tags": "low_stock", "updated_at": "2026-04-07 09:00:00", "notes": ""},
        {"name": "牛肉", "quantity": "0", "unit": "克", "location": "冷冻", "expiry_date": "",
         "low_stock_threshold": "500", "category": "冷冻肉类", "tags": "low_stock", "updated_at": "2026-03-20 10:00:00", "notes": ""},
        {"name": "燕麦奶", "quantity": "6", "unit": "瓶", "location": "冰箱", "expiry_date": "2026-04-20",
         "low_stock_threshold": "2", "category": "饮品", "tags": "", "updated_at": "2026-04-07 09:00:00", "notes": ""},
    ]
    fieldnames = ["name", "quantity", "unit", "location", "expiry_date", "low_stock_threshold", "category", "tags", "updated_at", "notes"]
    with open(user_dir / "items.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(items)

    # shopping.csv
    shopping = [
        {"name": "咖啡滤纸", "shopping_qty": "100", "unit": "个"},
        {"name": "鸡蛋", "shopping_qty": "24", "unit": "个"},
        {"name": "牛肉", "shopping_qty": "1000", "unit": "克"},
    ]
    with open(user_dir / "shopping.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["name", "shopping_qty", "unit"])
        w.writeheader()
        w.writerows(shopping)

    return user_dir


def cleanup_test_data():
    """>>> AUDIT CODE <<<"""
    user_dir = DATA_DIR / TEST_USER
    if user_dir.exists():
        shutil.rmtree(user_dir)
    # Clean up any request dirs created during test
    if REQUESTS_DIR.exists():
        for d in REQUESTS_DIR.iterdir():
            req_json = d / "request.json"
            if req_json.exists():
                meta = json.loads(req_json.read_text(encoding="utf-8"))
                if meta.get("user") == TEST_USER:
                    shutil.rmtree(d)


# ── Main simulation ──

def run_simulation():
    """>>> AUDIT CODE — full orchestrator simulation <<<"""
    audit_lines.clear()
    audit_lines.append("# AUDIT LOG — Agent Pipeline Simulation\n")
    audit_lines.append(f"Generated: {datetime.now().isoformat()}\n")
    audit_lines.append(f"Request: `{TEST_REQUEST}`\n")
    audit_lines.append(f"User: `{TEST_USER}`\n")

    # Setup
    audit("Phase 0: Setup Test Data")
    user_dir = setup_test_data()
    audit_file("Initial items.csv", user_dir / "items.csv")
    audit_file("Initial shopping.csv", user_dir / "shopping.csv")

    # Generate initial metadata
    from app.csv_metadata import write_metadata_files
    write_metadata_files(user_dir)
    audit_file("Initial items_metadata.json", user_dir / "items_metadata.json")
    audit_file("Initial shopping_metadata.json", user_dir / "shopping_metadata.json")

    # Run with mocks
    from app.main import run as run_agent

    audit("Phase 1-5: Running Orchestrator (mocked LLM + sandbox)")

    with patch("app.agent_interface._call_llm", side_effect=mock_call_llm), \
         patch("app.main.run_in_sandbox", side_effect=mock_run_in_sandbox):

        result = run_agent(TEST_REQUEST, user_id=TEST_USER, language="zh-Hans", dry_run=False)

    # ── Examine final state ──
    audit("Phase 6: Final State Examination")
    audit_lines.append(f"\n`all_steps_done`: `{result['all_steps_done']}`\n")
    audit_lines.append(f"`applied`: `{result['applied']}`\n")
    audit_lines.append(f"`message`: `{result['message']}`\n")

    # Find the request dir
    req_dir = None
    for d in sorted(REQUESTS_DIR.iterdir(), reverse=True):
        rj = d / "request.json"
        if rj.exists():
            meta = json.loads(rj.read_text(encoding="utf-8"))
            if meta.get("user") == TEST_USER:
                req_dir = d
                break

    if req_dir:
        # >>> AUDIT CODE — copy audit.json to main_server/ for inspection <<<
        audit_json_src = req_dir / "audit.json"
        if audit_json_src.exists():
            audit_json_dst = BASE_DIR / "AUDIT_SAMPLE.json"
            shutil.copy2(audit_json_src, audit_json_dst)
            audit_lines.append(f"\n**audit.json** copied to `{audit_json_dst}`\n")

        audit("Request Directory Contents")
        audit_dir("Request dir", req_dir)
        audit_file("request.json", req_dir / "request.json")
        audit_file("plan.json", req_dir / "plan.json")
        audit_file("log.jsonl", req_dir / "log.jsonl")
        audit_file("result.json", req_dir / "result.json")

        audit("Pre-snapshot (for undo)")
        audit_dir("pre_snapshot", req_dir / "pre_snapshot")

        audit("Working Workspace (after execution)")
        audit_file("workspace/items.csv", req_dir / "workspace" / "items.csv")
        audit_file("workspace/shopping.csv", req_dir / "workspace" / "shopping.csv")

        # Check each run dir
        runs_dir = req_dir / "runs"
        if runs_dir.exists():
            for run in sorted(runs_dir.iterdir()):
                step_num = run.name
                audit(f"Run {step_num}")
                audit_dir(f"runs/{step_num}/input", run / "input")
                audit_dir(f"runs/{step_num}/output", run / "output")

        audit_file("final_diff.json", req_dir / "final_diff.json")

    audit("Final User Data (after apply)")
    audit_file("Final items.csv", user_dir / "items.csv")
    audit_file("Final shopping.csv", user_dir / "shopping.csv")

    # ── Verification checks ──
    audit("Verification Checks")
    checks = []

    # Check 1: 鸡蛋 quantity should be 27
    with open(user_dir / "items.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    egg = next((r for r in rows if r["name"] == "鸡蛋"), None)
    if egg and egg["quantity"] == "27":
        checks.append("✅ 鸡蛋 quantity: 3 → 27")
    else:
        checks.append(f"❌ 鸡蛋 quantity: expected 27, got {egg['quantity'] if egg else 'NOT FOUND'}")

    # Check 2: 牛肉 quantity should be 1000
    beef = next((r for r in rows if r["name"] == "牛肉"), None)
    if beef and beef["quantity"] == "1000":
        checks.append("✅ 牛肉 quantity: 0 → 1000")
    else:
        checks.append(f"❌ 牛肉 quantity: expected 1000, got {beef['quantity'] if beef else 'NOT FOUND'}")

    # Check 3: updated_at should be stamped on changed rows
    if egg and egg["updated_at"] != "2026-04-07 09:00:00":
        checks.append(f"✅ 鸡蛋 updated_at stamped: {egg['updated_at']}")
    else:
        checks.append(f"❌ 鸡蛋 updated_at NOT stamped (still {egg['updated_at'] if egg else 'N/A'})")

    # Check 4: 燕麦奶 should be unchanged
    oat = next((r for r in rows if r["name"] == "燕麦奶"), None)
    if oat and oat["quantity"] == "6" and oat["updated_at"] == "2026-04-07 09:00:00":
        checks.append("✅ 燕麦奶 unchanged (quantity=6, updated_at preserved)")
    else:
        checks.append(f"❌ 燕麦奶 was modified unexpectedly")

    # Check 5: 咖啡滤纸 removed from shopping.csv
    with open(user_dir / "shopping.csv", encoding="utf-8") as f:
        shop_rows = list(csv.DictReader(f))
    coffee_filter = next((r for r in shop_rows if r["name"] == "咖啡滤纸"), None)
    if coffee_filter is None:
        checks.append("✅ 咖啡滤纸 removed from shopping.csv")
    else:
        checks.append("❌ 咖啡滤纸 still in shopping.csv")

    # Check 6: Other shopping items preserved
    egg_shop = next((r for r in shop_rows if r["name"] == "鸡蛋"), None)
    beef_shop = next((r for r in shop_rows if r["name"] == "牛肉"), None)
    if egg_shop and beef_shop:
        checks.append("✅ 鸡蛋 and 牛肉 preserved in shopping.csv")
    else:
        checks.append("❌ Shopping items lost")

    # Check 7: pre_snapshot exists and has original data
    if req_dir:
        pre_items = req_dir / "pre_snapshot" / "items.csv"
        if pre_items.exists():
            with open(pre_items, encoding="utf-8") as f:
                pre_rows = list(csv.DictReader(f))
            pre_egg = next((r for r in pre_rows if r["name"] == "鸡蛋"), None)
            if pre_egg and pre_egg["quantity"] == "3":
                checks.append("✅ pre_snapshot preserved original data (鸡蛋 qty=3)")
            else:
                checks.append("❌ pre_snapshot has wrong data")
        else:
            checks.append("❌ pre_snapshot/items.csv missing")

    for check in checks:
        audit_lines.append(f"- {check}\n")

    # Cleanup
    audit("Cleanup")
    cleanup_test_data()
    audit_lines.append("Test data and request dirs cleaned up.\n")

    # Write audit log
    AUDIT_LOG.write_text("".join(audit_lines), encoding="utf-8")
    print(f"\n{'='*60}")
    print(f"  AUDIT LOG written to: {AUDIT_LOG}")
    print(f"{'='*60}")


if __name__ == "__main__":
    run_simulation()
