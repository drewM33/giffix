"""Fix agent — screenshot→Gemini→action loop that drives a BrowserSession
to resolve the diagnosed issue.

Usage:
    from backend.agents.fix import fix
    result = await fix(session, diagnosis)
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from backend.browser.actions import execute_step
from backend.browser.session import BrowserSession
from backend.config import FIX_MAX_STEPS, GEMINI_API_KEY, GEMINI_FIX_MODEL
from backend.models import Diagnosis

logger = logging.getLogger(__name__)

ACTION_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "status": {
            "type": "STRING",
            "enum": ["action", "done"],
        },
        "reasoning": {"type": "STRING"},
        "action": {
            "type": "OBJECT",
            "description": "The Playwright step to execute. Required when status is 'action'.",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": [
                        "click", "fill", "type", "press", "select",
                        "hover", "navigate", "wait", "wait_ms", "scroll",
                    ],
                },
                "selector": {"type": "STRING"},
                "text": {"type": "STRING"},
                "key": {"type": "STRING"},
                "value": {"type": "STRING"},
                "url": {"type": "STRING"},
                "dx": {"type": "NUMBER"},
                "dy": {"type": "NUMBER"},
                "ms": {"type": "NUMBER"},
                "index": {"type": "NUMBER"},
                "delay_ms": {"type": "NUMBER"},
                "timeout_ms": {"type": "NUMBER"},
                "state": {"type": "STRING"},
                "wait_until": {"type": "STRING"},
                "full_page": {"type": "BOOLEAN"},
            },
        },
        "progress_note": {"type": "STRING"},
    },
    "required": ["status", "reasoning"],
}


def _system_prompt(fix_intent: str, fix_description: str) -> str:
    return f"""You are the fix agent for Fix GIF. You are looking at a live browser page that
has a known issue. Your job is to execute UI actions (clicks, typing, menu
selections, etc.) to fix the issue.

FIX GOAL: {fix_intent}

HOW TO FIX IT: {fix_description}

You will receive a screenshot of the current page state. Decide the single
next action to take. Return a JSON object with:

- "status": "action" if you need to perform an action, or "done" if the fix
  is complete.
- "reasoning": a short sentence explaining why you chose this action.
- "action": (required when status is "action") a step object with an "action"
  key and the relevant parameters. Supported actions:
    click     — {{ "action": "click", "selector": "<css>" }}
    fill      — {{ "action": "fill", "selector": "<css>", "text": "<value>" }}
    type      — {{ "action": "type", "text": "<keys>" }} (or with selector)
    press     — {{ "action": "press", "key": "<key>" }} (e.g. "Enter", "Tab")
    select    — {{ "action": "select", "selector": "<css>", "value": "<option>" }}
    hover     — {{ "action": "hover", "selector": "<css>" }}
    navigate  — {{ "action": "navigate", "url": "<url>" }}
    wait      — {{ "action": "wait", "selector": "<css>" }}
    wait_ms   — {{ "action": "wait_ms", "ms": <number> }}
    scroll    — {{ "action": "scroll", "dy": <pixels> }}
- "progress_note": a short human-readable note on what you just decided to do.

Use precise CSS selectors. Prefer IDs, data attributes, and ARIA roles.
When you believe the fix is complete, return status "done" with reasoning that
explains why the fix is finished.

Return ONLY the JSON object — no prose, no markdown.
"""


def _client() -> genai.Client:
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in."
        )
    return genai.Client(api_key=GEMINI_API_KEY)


@dataclass
class FixStepLog:
    step_number: int
    reasoning: str
    action: dict | None
    progress_note: str
    screenshot_path: Path | None = None
    error: str | None = None


@dataclass
class FixResult:
    success: bool
    steps_taken: int
    steps: list[FixStepLog] = field(default_factory=list)
    final_screenshot: Path | None = None
    error: str | None = None


async def fix(
    session: BrowserSession,
    diagnosis: Diagnosis,
    *,
    max_steps: int | None = None,
) -> FixResult:
    """Drive the browser to fix the diagnosed issue.

    Loops: screenshot → Gemini → action → repeat, until Gemini signals
    "done" or *max_steps* is exhausted.
    """
    if session.page is None:
        raise RuntimeError("BrowserSession has no active page — call launch() first")

    max_steps = max_steps if max_steps is not None else FIX_MAX_STEPS
    scenario = session.scenario
    fix_description = scenario.get("fix_description", "") or diagnosis.fix_steps
    fix_intent = diagnosis.fix_intent

    client = _client()
    system = _system_prompt(fix_intent, fix_description)
    config = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=ACTION_RESPONSE_SCHEMA,
        temperature=0.0,
    )

    steps_log: list[FixStepLog] = []

    for step_num in range(1, max_steps + 1):
        # --- Screenshot ---
        ss_name = f"fix_step_{step_num:03d}"
        ss_path = await session.screenshot(ss_name)
        logger.info("[%s] fix step %d/%d — screenshot %s", session.job_id, step_num, max_steps, ss_path)

        # --- Send to Gemini ---
        image_bytes = ss_path.read_bytes()
        contents = [
            types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            types.Part.from_text(
                text=f"Step {step_num}/{max_steps}. Look at the screenshot and decide the next action to fix the issue."
            ),
        ]

        logger.info("[%s] calling Gemini model=%s step=%d", session.job_id, GEMINI_FIX_MODEL, step_num)
        response = None
        for attempt in range(5):
            try:
                response = await client.aio.models.generate_content(
                    model=GEMINI_FIX_MODEL,
                    contents=contents,
                    config=config,
                )
                break
            except Exception as api_err:
                if attempt < 4 and "503" in str(api_err):
                    wait = 2 ** attempt
                    logger.warning("[%s] Gemini 503 at step %d, retrying in %ds (attempt %d/5)", session.job_id, step_num, wait, attempt + 1)
                    await asyncio.sleep(wait)
                else:
                    raise
        if response is None:
            raise RuntimeError(f"Gemini API failed after 5 retries at step {step_num}")

        raw = response.text or ""
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as e:
            logger.error("[%s] Gemini returned non-JSON at step %d: %s", session.job_id, step_num, raw[:500])
            entry = FixStepLog(
                step_number=step_num,
                reasoning="",
                action=None,
                progress_note="",
                screenshot_path=ss_path,
                error=f"Non-JSON response: {e}",
            )
            steps_log.append(entry)
            continue

        status = payload.get("status", "action")
        reasoning = payload.get("reasoning", "")
        action_dict = payload.get("action")
        progress_note = payload.get("progress_note", "")

        logger.info("[%s] step %d: status=%s reasoning=%s", session.job_id, step_num, status, reasoning)

        # --- Done? ---
        if status == "done":
            final_ss = await session.screenshot("fix_done")
            entry = FixStepLog(
                step_number=step_num,
                reasoning=reasoning,
                action=None,
                progress_note=progress_note,
                screenshot_path=final_ss,
            )
            steps_log.append(entry)
            logger.info("[%s] fix agent signaled DONE at step %d", session.job_id, step_num)
            return FixResult(
                success=True,
                steps_taken=step_num,
                steps=steps_log,
                final_screenshot=final_ss,
            )

        # --- Execute action ---
        if not action_dict or "action" not in action_dict:
            logger.warning("[%s] step %d: status=action but no action dict provided", session.job_id, step_num)
            entry = FixStepLog(
                step_number=step_num,
                reasoning=reasoning,
                action=action_dict,
                progress_note=progress_note,
                screenshot_path=ss_path,
                error="Missing action dict",
            )
            steps_log.append(entry)
            continue

        entry = FixStepLog(
            step_number=step_num,
            reasoning=reasoning,
            action=action_dict,
            progress_note=progress_note,
            screenshot_path=ss_path,
        )

        try:
            await execute_step(
                session.page,
                action_dict,
                screenshot_dir=session.artifacts_dir,
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("[%s] step %d action failed: %s", session.job_id, step_num, exc)
            entry.error = str(exc)

        steps_log.append(entry)

    # Exhausted max steps without "done"
    final_ss = await session.screenshot("fix_max_steps")
    logger.warning("[%s] fix agent exhausted %d steps without 'done'", session.job_id, max_steps)
    return FixResult(
        success=False,
        steps_taken=max_steps,
        steps=steps_log,
        final_screenshot=final_ss,
        error=f"Exhausted {max_steps} steps without completion",
    )
