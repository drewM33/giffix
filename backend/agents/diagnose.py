"""Diagnose agent — Gemini Flash takes a screenshot + problem text and returns
a structured JSON diagnosis with the detected app and a fix plan.

Usage:
    from backend.agents.diagnose import diagnose
    d = await diagnose(screenshot_path, problem_text)
    print(d.detected_app)
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from backend.config import GEMINI_API_KEY, GEMINI_DIAGNOSE_MODEL
from backend.models import Diagnosis

logger = logging.getLogger(__name__)


RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "detected_app": {"type": "STRING"},
        "detected_url": {"type": "STRING"},
        "problem_type": {"type": "STRING"},
        "root_cause": {"type": "STRING"},
        "fix_intent": {"type": "STRING"},
        "fix_steps": {"type": "STRING"},
        "confidence": {"type": "NUMBER"},
    },
    "required": [
        "detected_app",
        "problem_type",
        "root_cause",
        "fix_intent",
        "fix_steps",
        "confidence",
    ],
}


def _system_prompt() -> str:
    return """You are the diagnose agent for Fix GIF, a tool that turns a user's screenshot of a broken-app problem into a short demo GIF showing the fix.

Your job: look at the screenshot + the user's problem description, identify WHICH application or website is shown, and produce a diagnosis with a fix plan.

Instructions:
- `detected_app`: The name of the application or website visible in the screenshot (e.g. "Google Sheets", "Notion", "Gmail", "Slack", "Google Gemini", "VS Code", "Figma", "GitHub", etc.). Be specific.
- `detected_url`: If you can determine the URL from the screenshot (e.g. visible address bar, recognizable UI), provide it. Otherwise leave empty.
- `problem_type`: A short category for the issue (e.g. "formula_error", "ui_bug", "button_not_working", "permission_issue", "formatting", "configuration").
- `root_cause`: One sentence in plain English explaining what's wrong.
- `fix_intent`: One sentence describing what a successful fix would accomplish.
- `fix_steps`: A concise step-by-step description of the UI actions needed to fix this issue. Be specific about what to click, type, select, etc.
- `confidence`: Your confidence in the diagnosis, 0.0–1.0.

If the user provides an app name or URL hint, use it to improve your diagnosis.

Return ONLY the JSON object — no prose, no markdown.
"""


def _client() -> genai.Client:
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in."
        )
    return genai.Client(api_key=GEMINI_API_KEY)


async def diagnose(
    screenshot_path: str | Path,
    problem: str,
    app_hint: str = "",
) -> Diagnosis:
    """Run the diagnose agent and return a parsed Diagnosis."""
    screenshot_path = Path(screenshot_path)
    if not screenshot_path.exists():
        raise FileNotFoundError(f"Screenshot not found: {screenshot_path}")

    image_bytes = screenshot_path.read_bytes()
    client = _client()

    user_text = f"User's problem description: {problem}"
    if app_hint:
        user_text += f"\nUser-provided app name or URL: {app_hint}"
    user_text += "\n\nDiagnose the issue and describe the fix steps."

    contents = [
        types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
        types.Part.from_text(text=user_text),
    ]

    config = types.GenerateContentConfig(
        system_instruction=_system_prompt(),
        response_mime_type="application/json",
        response_schema=RESPONSE_SCHEMA,
        temperature=0.0,
    )

    logger.info("Calling Gemini model=%s for diagnosis", GEMINI_DIAGNOSE_MODEL)
    response = None
    for attempt in range(5):
        try:
            response = await client.aio.models.generate_content(
                model=GEMINI_DIAGNOSE_MODEL,
                contents=contents,
                config=config,
            )
            break
        except Exception as api_err:
            if attempt < 4 and "503" in str(api_err):
                wait = 2 ** attempt
                logger.warning("Gemini 503 during diagnosis, retrying in %ds (attempt %d/5)", wait, attempt + 1)
                await asyncio.sleep(wait)
            else:
                raise
    if response is None:
        raise RuntimeError("Gemini API failed after 5 retries during diagnosis")

    raw = response.text or ""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Gemini returned non-JSON: %s", raw[:500])
        raise RuntimeError(f"Diagnose agent returned non-JSON: {e}") from e

    return Diagnosis.model_validate(payload)
