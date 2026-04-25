"""Tests for the pipeline's routing safety net.

The pipeline must refuse to produce blank GIFs when:
- the detected surface is the browser/OS chrome (no real webpage to drive)
- the fix description targets a native (non-webpage) UI
- no usable URL can be derived for an unknown app

Run:
    python -m pytest tests/test_pipeline_routing.py -v
"""

from __future__ import annotations

import pytest

from backend.models import Diagnosis
from backend.pipeline import _unautomatable_reason


def _diag(
    *,
    detected_app: str = "Some App",
    fix_intent: str = "Do the thing.",
    fix_steps: str = "Click the thing.",
    problem_type: str = "ui_bug",
    root_cause: str = "Something is wrong.",
    confidence: float = 0.9,
) -> Diagnosis:
    return Diagnosis(
        detected_app=detected_app,
        problem_type=problem_type,
        root_cause=root_cause,
        fix_intent=fix_intent,
        fix_steps=fix_steps,
        confidence=confidence,
    )


# ---------------------------------------------------------------------------
# Apps we refuse to drive
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "app",
    [
        "Google Chrome",
        "chrome",
        "Safari",
        "Firefox",
        "Microsoft Edge",
        "Brave",
        "macOS",
        "Windows 11",
        "Finder",
        "Terminal",
        "VS Code",
    ],
)
def test_refuses_browser_and_os_chrome(app: str):
    reason = _unautomatable_reason(_diag(detected_app=app))
    assert reason is not None
    assert app in reason or app.lower() in reason.lower()


# ---------------------------------------------------------------------------
# Fix descriptions that target native UI
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "fix_text",
    [
        "Click the puzzle icon in the browser toolbar.",
        "Open the chrome toolbar and pin the extension.",
        "Type the URL in the address bar.",
        "Open System Preferences and toggle the setting.",
        "Right-click on the desktop and pick New Folder.",
        "Drag the app to the dock.",
        "Click the menu bar icon at the top of the screen.",
    ],
)
def test_refuses_native_ui_fixes(fix_text: str):
    reason = _unautomatable_reason(_diag(fix_steps=fix_text))
    assert reason is not None


def test_refuses_extension_removal_specifically():
    """The exact failure case from the user's bug report."""
    diag = _diag(
        detected_app="Browser",
        fix_intent="Remove unwanted extensions from the Google Chrome browser toolbar.",
        fix_steps="Click the puzzle icon, then click the three-dot menu next to "
                  "the extension, then click Remove from Chrome.",
    )
    reason = _unautomatable_reason(diag)
    assert reason is not None
    assert "chrome://extensions/" in reason


# ---------------------------------------------------------------------------
# Apps we should still attempt
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "app",
    [
        "Google Sheets",
        "Notion",
        "Gmail",
        "Slack",
        "Linear",
        "Figma",
        "Some Random Web App",
    ],
)
def test_allows_real_webapp_fixes(app: str):
    reason = _unautomatable_reason(_diag(
        detected_app=app,
        fix_intent="Click the share button and change permissions.",
        fix_steps="Click Share, then change the dropdown to View only.",
    ))
    assert reason is None
