"""The five canonical scenarios Fix GIF supports.

Day 1: only `fix_description` and metadata are consumed (by the diagnose
prompt and the pipeline router).

Day 2: `setup_steps` are filled in — each is a list of action dicts executed
by the Playwright step runner (backend/browser/actions.py). They reproduce
the "broken" state so the fix agent (Day 3) has something to repair.

Replace REPLACE_WITH_SANDBOX_ID / REPLACE_WITH_SANDBOX_PAGE with real
sandbox URLs before running live.
"""

from __future__ import annotations

from typing import Any, Dict, List, TypedDict


class Scenario(TypedDict):
    id: str
    software: str
    title: str
    url: str
    auth_file: str
    setup_steps: List[Dict[str, Any]]
    fix_description: str


SCENARIOS: Dict[str, Scenario] = {
    # ------------------------------------------------------------------
    # Google Sheets — VLOOKUP breaks when dragged (missing $-locks)
    # ------------------------------------------------------------------
    "sheets_vlookup": {
        "id": "sheets_vlookup",
        "software": "google_sheets",
        "title": "VLOOKUP returns #N/A when dragged",
        "url": "https://docs.google.com/spreadsheets/d/REPLACE_WITH_SANDBOX_ID/edit",
        "auth_file": "backend/auth/google.json",
        "setup_steps": [
            {"action": "wait", "selector": "#docs-editor", "timeout_ms": 20000},
            {"action": "screenshot", "name": "sheets_loaded"},
            # Click into cell E2 (the first VLOOKUP cell)
            {"action": "click", "selector": "[data-sheets-value] >> text=E2", "timeout_ms": 5000},
            {"action": "wait_ms", "ms": 500},
            # Type a VLOOKUP without $-locks so it breaks when dragged
            {"action": "fill", "selector": "#t-formula-bar-input textarea, .cell-input", "text": "=VLOOKUP(A2,B:C,2,FALSE)"},
            {"action": "press", "key": "Enter"},
            {"action": "wait_ms", "ms": 1000},
            {"action": "screenshot", "name": "vlookup_entered"},
        ],
        "fix_description": "Lock the VLOOKUP range with $ signs so the formula keeps the right table when dragged.",
    },

    # ------------------------------------------------------------------
    # Google Sheets — column shows raw floats instead of currency
    # ------------------------------------------------------------------
    "sheets_format": {
        "id": "sheets_format",
        "software": "google_sheets",
        "title": "Number column displays as raw float instead of currency",
        "url": "https://docs.google.com/spreadsheets/d/REPLACE_WITH_SANDBOX_ID/edit",
        "auth_file": "backend/auth/google.json",
        "setup_steps": [
            {"action": "wait", "selector": "#docs-editor", "timeout_ms": 20000},
            {"action": "screenshot", "name": "sheets_loaded"},
            # Click column D header to select the whole column
            {"action": "click", "selector": "[data-sheets-value] >> text=D"},
            {"action": "wait_ms", "ms": 500},
            {"action": "screenshot", "name": "column_selected"},
        ],
        "fix_description": "Apply currency formatting to the selected column via Format → Number → Currency.",
    },

    # ------------------------------------------------------------------
    # Notion — page shared with wrong permission level
    # ------------------------------------------------------------------
    "notion_share": {
        "id": "notion_share",
        "software": "notion",
        "title": "Page shared with the wrong permission level",
        "url": "https://www.notion.so/REPLACE_WITH_SANDBOX_PAGE",
        "auth_file": "backend/auth/notion.json",
        "setup_steps": [
            {"action": "wait", "selector": ".notion-page-content, .notion-frame", "timeout_ms": 20000},
            {"action": "screenshot", "name": "notion_loaded"},
            # Open the Share dialog
            {"action": "click", "selector": "text=Share"},
            {"action": "wait", "selector": "[role=dialog]", "timeout_ms": 5000},
            {"action": "wait_ms", "ms": 500},
            {"action": "screenshot", "name": "share_dialog_open"},
        ],
        "fix_description": "Open Share, change the workspace permission from Can edit to Can view.",
    },

    # ------------------------------------------------------------------
    # Gmail — newsletter clutters inbox
    # ------------------------------------------------------------------
    "gmail_filter": {
        "id": "gmail_filter",
        "software": "gmail",
        "title": "Newsletter clutters inbox — needs auto-archive filter",
        "url": "https://mail.google.com/mail/u/0/#inbox",
        "auth_file": "backend/auth/google.json",
        "setup_steps": [
            {"action": "wait", "selector": "[role=main]", "timeout_ms": 20000},
            {"action": "screenshot", "name": "inbox_loaded"},
            # Click the first newsletter-looking email to open it
            {"action": "click", "selector": "tr.zA >> nth=0", "timeout_ms": 5000},
            {"action": "wait_ms", "ms": 1500},
            {"action": "screenshot", "name": "email_open"},
        ],
        "fix_description": "Create a Gmail filter that matches the sender and applies Skip Inbox + Apply Label.",
    },

    # ------------------------------------------------------------------
    # Slack — notifications too noisy
    # ------------------------------------------------------------------
    "slack_notify": {
        "id": "slack_notify",
        "software": "slack",
        "title": "Notifications too noisy on a busy channel",
        "url": "https://app.slack.com/client/REPLACE_WITH_WORKSPACE_ID",
        "auth_file": "backend/auth/slack.json",
        "setup_steps": [
            {"action": "wait", "selector": "[data-qa=virtual-list-item]", "timeout_ms": 20000},
            {"action": "screenshot", "name": "slack_loaded"},
            # Click channel header to access settings
            {"action": "click", "selector": "[data-qa=channel-header-info]", "timeout_ms": 5000},
            {"action": "wait_ms", "ms": 800},
            {"action": "screenshot", "name": "channel_details_open"},
        ],
        "fix_description": "Open the channel's notification preferences and set them to Mentions only.",
    },
}


def get(scenario_id: str) -> Scenario:
    if scenario_id not in SCENARIOS:
        raise KeyError(f"Unknown scenario: {scenario_id}")
    return SCENARIOS[scenario_id]


def all_ids() -> List[str]:
    return list(SCENARIOS.keys())


_APP_ALIASES: Dict[str, str] = {
    "google sheets": "sheets_vlookup",
    "sheets": "sheets_vlookup",
    "notion": "notion_share",
    "gmail": "gmail_filter",
    "slack": "slack_notify",
}


def lookup_by_app(detected_app: str) -> Scenario | None:
    """Best-effort match from a free-form app name to a known scenario.

    Returns None if no match — the pipeline will build a dynamic scenario.
    """
    key = detected_app.strip().lower()
    scenario_id = _APP_ALIASES.get(key)
    if scenario_id:
        return SCENARIOS[scenario_id]
    for alias, sid in _APP_ALIASES.items():
        if alias in key or key in alias:
            return SCENARIOS[sid]
    return None


def prompt_catalog() -> str:
    """Human-readable list of scenarios for the diagnose prompt."""
    lines = []
    for s in SCENARIOS.values():
        lines.append(f"- {s['id']} ({s['software']}): {s['title']}. Fix: {s['fix_description']}")
    return "\n".join(lines)
