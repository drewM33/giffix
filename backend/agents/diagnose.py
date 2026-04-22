"""Diagnose agent — Gemini Flash takes a screenshot + problem text and returns
a structured JSON diagnosis routing the issue to one of the canonical
scenarios.

Usage:
    from backend.agents.diagnose import diagnose
    d = await diagnose(screenshot_path, problem_text)
    print(d.canonical_scenario)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from backend.config import GEMINI_API_KEY, GEMINI_DIAGNOSE_MODEL
from backend.models import Diagnosis
from backend.scenarios.registry import all_ids, prompt_catalog

logger = logging.getLogger(__name__)


# Schema passed to Gemini's structured-output mode. Mirrors `Diagnosis`.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "software": {
            "type": "STRING",
            "enum": ["google_sheets", "notion", "gmail", "slack", "unknown"],
        },
        "problem_type": {
            "type": "STRING",
            "enum": [
                "formula_error",
                "ui_misconfiguration",
                "missing_setting",
                "permission_issue",
                "other",
            ],
        },
        "root_cause": {"type": "STRING"},
        "canonical_scenario": {
            "type": "STRING",
            "enum": all_ids() + ["unsupported"],
        },
        "fix_intent": {"type": "STRING"},
        "confidence": {"type": "NUMBER"},
    },
    "required": [
        "software",
        "problem_type",
        "root_cause",
        "canonical_scenario",
        "fix_intent",
        "confidence",
    ],
}


def _system_prompt() -> str:
    return f"""You are the diagnose agent for Fix GIF, a tool that turns a user's screenshot of a broken-app problem into a short demo GIF showing the fix.

Your job: look at the screenshot + the user's one-line problem description, and route it to exactly ONE of the supported canonical scenarios below. If the problem clearly does not match any of them, return canonical_scenario = "unsupported".

Supported scenarios:
{prompt_catalog()}

Routing rules:
- Choose the scenario whose `fix_description` most directly resolves what's visible in the screenshot.
- Be conservative: if confidence < 0.5, return "unsupported" rather than mis-route.
- `software` should reflect what the screenshot actually shows (use "unknown" if you can't tell).
- `root_cause` is one sentence in plain English.
- `fix_intent` is one sentence describing what a successful fix would accomplish (used downstream as the goal for the fix agent).
- `confidence` is your overall confidence in the routing, 0.0–1.0.

Return ONLY the JSON object — no prose, no markdown.
"""


def _client() -> genai.Client:
    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not set. Copy .env.example to .env and fill it in."
        )
    return genai.Client(api_key=GEMINI_API_KEY)


async def diagnose(screenshot_path: str | Path, problem: str) -> Diagnosis:
    """Run the diagnose agent and return a parsed Diagnosis."""
    screenshot_path = Path(screenshot_path)
    if not screenshot_path.exists():
        raise FileNotFoundError(f"Screenshot not found: {screenshot_path}")

    image_bytes = screenshot_path.read_bytes()
    client = _client()

    contents = [
        types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
        types.Part.from_text(
            text=f"User's problem description: {problem}\n\n"
            "Diagnose the issue and route it to one of the supported scenarios."
        ),
    ]

    config = types.GenerateContentConfig(
        system_instruction=_system_prompt(),
        response_mime_type="application/json",
        response_schema=RESPONSE_SCHEMA,
        temperature=0.0,
    )

    logger.info("Calling Gemini model=%s for diagnosis", GEMINI_DIAGNOSE_MODEL)
    response = await client.aio.models.generate_content(
        model=GEMINI_DIAGNOSE_MODEL,
        contents=contents,
        config=config,
    )

    raw = response.text or ""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("Gemini returned non-JSON: %s", raw[:500])
        raise RuntimeError(f"Diagnose agent returned non-JSON: {e}") from e

    return Diagnosis.model_validate(payload)
