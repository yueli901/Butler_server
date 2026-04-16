"""Agent interface — LLM calls for plan, review, step execution, retry, and compose."""

from __future__ import annotations

import json
import re
import urllib.request
import urllib.error
from datetime import date
from pathlib import Path
from typing import List, Dict

from .config import OPENAI_API_KEY, OPENAI_MODEL, OPENAI_API_URL, PROMPTS_DIR, DEFAULT_LANGUAGE
from .task_models import CodePayload
from .csv_metadata import read_metadata_json


def _load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def _load_context(today: str, language: str) -> str:
    """Load context.md with today/language filled in."""
    raw = _load_prompt("context")
    return raw.format(today=today, language=language)


def _call_llm(messages: List[Dict]) -> str:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not set.")
    body = json.dumps({"model": OPENAI_MODEL, "messages": messages, "temperature": 0.1}).encode()
    req = urllib.request.Request(OPENAI_API_URL, data=body, headers={
        "Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode())["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"LLM API {e.code}: {e.read().decode(errors='replace')}") from e


def _extract_json(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = "\n".join(l for l in text.split("\n") if not l.strip().startswith("```"))
    return json.loads(text)


def _extract_code(raw: str) -> str:
    m = re.search(r"```(?:python)?\s*\n(.*?)```", raw, re.DOTALL)
    return m.group(1).strip() if m else raw.strip()


def _extract_pending_steps(raw: str) -> list | None:
    """Extract optional pending_steps replacement list from step response.

    Returns the new pending steps list, or None if no JSON block found.
    """
    m = re.search(r"```json\s*\n(.*?)```", raw, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group(1).strip())
        if "pending_steps" in data and isinstance(data["pending_steps"], list):
            return data["pending_steps"]
        return None
    except (json.JSONDecodeError, ValueError, AttributeError):
        return None


# ── Plan ──

def make_plan(request: str, workspace: Path, language: str = DEFAULT_LANGUAGE) -> dict:
    today = date.today().isoformat()
    context = _load_context(today, language)
    prompt = _load_prompt("plan").format(context=context)
    metadata = read_metadata_json(workspace)
    raw = _call_llm([
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"CURRENT UP-TO-DATE DATA METADATA (reflects all changes from previous steps):\n{metadata}\n\nUSER REQUEST:\n{request}"},
    ])
    plan = _extract_json(raw)
    print(f"  [plan] type={plan.get('type')}, {len(plan.get('steps', []))} steps")
    return plan


def review_plan(request: str, plan: dict, language: str = DEFAULT_LANGUAGE) -> dict:
    today = date.today().isoformat()
    context = _load_context(today, language)
    prompt = _load_prompt("review_plan").format(
        context=context, request=request, plan=json.dumps(plan, ensure_ascii=False, indent=2))
    raw = _call_llm([{"role": "user", "content": prompt}])
    stripped = raw.strip()
    if stripped == "APPROVED":
        print(f"  [review] APPROVED (no changes)")
        return plan
    reviewed = _extract_json(raw)
    print(f"  [review] corrected → type={reviewed.get('type')}, {len(reviewed.get('steps', []))} steps")
    return reviewed


# ── Step execution ──

def generate_step_code(request: str, plan: dict, step: dict, log_text: str,
                       workspace: Path, language: str = DEFAULT_LANGUAGE) -> CodePayload:
    today = date.today().isoformat()
    context = _load_context(today, language)
    prompt = _load_prompt("step").format(
        context=context, language=language,
        step=json.dumps(step, ensure_ascii=False, indent=2),
        plan=json.dumps(plan, ensure_ascii=False, indent=2),
        log=log_text or "(no previous steps)")
    metadata = read_metadata_json(workspace)
    raw = _call_llm([
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"CURRENT UP-TO-DATE DATA METADATA (reflects all changes from previous steps):\n{metadata}"},
    ])
    code = _extract_code(raw)
    print(f"  [codegen] step {step.get('id')}: {len(code)} chars")
    return CodePayload(request_text=request, code=code, raw_response=raw)



# ── Compose message ──

def compose_message(request: str, diff_text: str, log_text: str,
                    language: str = DEFAULT_LANGUAGE) -> str:
    """Compose a clean user-facing message from execution log + diff."""
    prompt = _load_prompt("compose_message").format(
        request=request, diff=diff_text or "(no changes)",
        log=log_text or "(no log)", language=language)
    return _call_llm([{"role": "user", "content": prompt}]).strip()


def summarize_sync_changes(diff_text: str, language: str = DEFAULT_LANGUAGE) -> str:
    """Summarize manual sync changes into a short human-readable sentence."""
    prompt = _load_prompt("summarize_sync").format(
        diff=diff_text or "(no changes)", language=language)
    try:
        return _call_llm([{"role": "user", "content": prompt}]).strip()
    except Exception as e:
        print(f"[summarize_sync] LLM call failed: {e}")
        return ""


def summarize_request_title(whisper_text: str, apple_text: str = "",
                            language: str = DEFAULT_LANGUAGE) -> str:
    """Generate a concise title for a voice request from transcriptions."""
    prompt = _load_prompt("summarize_request").format(
        whisper_text=whisper_text or "",
        apple_text=apple_text or whisper_text or "",
        language=language)
    try:
        return _call_llm([{"role": "user", "content": prompt}]).strip().strip('"')
    except Exception as e:
        print(f"[summarize_request] LLM call failed: {e}")
        return ""


def translate_workspace_csvs(items_csv: str, shopping_csv: str,
                             target_language: str) -> tuple[str, str] | None:
    """Translate both CSV files to target language via LLM.

    Returns (new_items_csv, new_shopping_csv) or None on failure.
    """
    prompt = _load_prompt("translate_data").format(
        target_language=target_language,
        items_csv=items_csv,
        shopping_csv=shopping_csv)
    try:
        response = _call_llm([{"role": "user", "content": prompt}])
    except Exception as e:
        print(f"[translate] LLM call failed: {e}")
        return None

    # Parse two ```csv blocks from the response
    blocks = re.findall(r"```(?:csv)?\s*\n(.*?)```", response, re.DOTALL)
    if len(blocks) < 1:
        print(f"[translate] no CSV blocks found in response")
        return None

    new_items = blocks[0].strip()
    new_shopping = blocks[1].strip() if len(blocks) >= 2 else shopping_csv
    return new_items, new_shopping
