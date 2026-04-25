"""Day 3 tests — verifies the fix agent loop against a local test page
with mocked Gemini responses (no real API calls).

Run:
    python -m pytest tests/test_fix_agent.py -v
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.agents.fix import FixResult, fix
from backend.browser.session import BrowserSession
from backend.models import Diagnosis


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

TEST_HTML = textwrap.dedent("""\
    <!DOCTYPE html>
    <html>
    <head><title>Fix Agent Test Page</title></head>
    <body>
        <h1 id="title">Broken Page</h1>
        <input id="name" type="text" value="wrong value" />
        <button id="apply">Apply</button>
        <p id="status">not fixed</p>
        <select id="format">
            <option value="raw">Raw</option>
            <option value="currency">Currency</option>
        </select>
        <script>
            document.getElementById("apply").addEventListener("click", () => {
                document.getElementById("status").textContent = "fixed!";
            });
        </script>
    </body>
    </html>
""")

DIAGNOSIS = Diagnosis(
    detected_app="Google Sheets",
    problem_type="ui_misconfiguration",
    root_cause="Number column shows raw floats instead of currency.",
    fix_intent="Apply currency formatting to the selected column.",
    fix_steps="Select the column, open Format > Number > Currency.",
    confidence=0.95,
)


@pytest.fixture()
def test_page_path(tmp_path: Path) -> Path:
    p = tmp_path / "fix_test.html"
    p.write_text(TEST_HTML)
    return p


@pytest.fixture()
def artifacts_dir(tmp_path: Path) -> Path:
    d = tmp_path / "artifacts"
    d.mkdir()
    return d


def _make_scenario(html_path: Path) -> dict:
    return {
        "id": "test_fix",
        "software": "test",
        "title": "Fix agent test scenario",
        "url": f"file://{html_path}",
        "auth_file": "backend/auth/nonexistent.json",
        "setup_steps": [],
        "fix_description": "Clear the input, type the correct value, and click Apply.",
    }


def _gemini_response(payload: dict) -> MagicMock:
    """Build a mock Gemini response object with .text returning JSON."""
    resp = MagicMock()
    resp.text = json.dumps(payload)
    return resp


def _patch_gemini(responses: list[dict]):
    """Patch the genai.Client so generate_content returns canned responses in order."""
    mock_client = MagicMock()
    mock_aio = MagicMock()
    mock_models = MagicMock()

    side_effects = [_gemini_response(r) for r in responses]
    mock_models.generate_content = AsyncMock(side_effect=side_effects)
    mock_aio.models = mock_models
    mock_client.return_value.aio = mock_aio

    return patch("backend.agents.fix.genai.Client", mock_client)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fix_loop_runs_actions_and_completes(test_page_path: Path, artifacts_dir: Path):
    """The fix loop executes actions from mocked Gemini and stops on 'done'."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": "Clear the input field first.",
            "action": {"action": "fill", "selector": "#name", "text": "correct value"},
            "progress_note": "Clearing input.",
        },
        {
            "status": "action",
            "reasoning": "Click Apply to submit the fix.",
            "action": {"action": "click", "selector": "#apply"},
            "progress_note": "Clicking Apply.",
        },
        {
            "status": "done",
            "reasoning": "The status now shows 'fixed!'. The fix is complete.",
            "progress_note": "Fix verified.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-1", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=10)

    assert result.success is True
    assert result.steps_taken == 3
    assert len(result.steps) == 3
    assert result.final_screenshot is not None
    assert result.final_screenshot.exists()

    # Verify step screenshots were created
    for step_log in result.steps:
        assert step_log.screenshot_path is not None
        assert step_log.screenshot_path.exists()


@pytest.mark.asyncio
async def test_fix_loop_stops_at_max_steps(test_page_path: Path, artifacts_dir: Path):
    """If Gemini never returns 'done', the loop stops at max_steps."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": f"Action {i}.",
            "action": {"action": "wait_ms", "ms": 50},
            "progress_note": f"Step {i}.",
        }
        for i in range(1, 6)
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-2", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=3)

    assert result.success is False
    assert result.steps_taken == 3
    assert "Exhausted" in (result.error or "")
    assert result.final_screenshot is not None


@pytest.mark.asyncio
async def test_fix_loop_handles_bad_json(test_page_path: Path, artifacts_dir: Path):
    """Non-JSON Gemini response is logged and the loop continues."""
    scenario = _make_scenario(test_page_path)

    mock_client = MagicMock()
    mock_aio = MagicMock()
    mock_models = MagicMock()

    bad_resp = MagicMock()
    bad_resp.text = "this is not json"
    good_resp = _gemini_response({
        "status": "done",
        "reasoning": "Fix is complete.",
        "progress_note": "Done.",
    })
    mock_models.generate_content = AsyncMock(side_effect=[bad_resp, good_resp])
    mock_aio.models = mock_models
    mock_client.return_value.aio = mock_aio

    with patch("backend.agents.fix.genai.Client", mock_client):
        async with BrowserSession("fix-test-3", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=5)

    assert result.success is True
    assert result.steps_taken == 2
    assert result.steps[0].error is not None
    assert "Non-JSON" in result.steps[0].error


@pytest.mark.asyncio
async def test_fix_loop_handles_action_error(test_page_path: Path, artifacts_dir: Path):
    """If a Playwright action fails, the step is logged with an error and the loop continues."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": "Click a nonexistent element.",
            "action": {"action": "click", "selector": "#does-not-exist", "timeout_ms": 500},
            "progress_note": "Trying bad selector.",
        },
        {
            "status": "done",
            "reasoning": "Moving on — fix is complete.",
            "progress_note": "Done.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-4", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=5)

    assert result.success is True
    assert result.steps_taken == 2
    assert result.steps[0].error is not None


@pytest.mark.asyncio
async def test_fix_loop_handles_missing_action_dict(test_page_path: Path, artifacts_dir: Path):
    """If Gemini returns status=action but no action dict, the step is skipped gracefully."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": "Forgot to include the action.",
            "progress_note": "Oops.",
        },
        {
            "status": "done",
            "reasoning": "All done.",
            "progress_note": "Done.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-5", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=5)

    assert result.success is True
    assert result.steps_taken == 2
    assert result.steps[0].error == "Missing action dict"


@pytest.mark.asyncio
async def test_fix_loop_immediate_done(test_page_path: Path, artifacts_dir: Path):
    """If Gemini says 'done' on the first step, the loop exits with 1 step."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "done",
            "reasoning": "The page already looks correct.",
            "progress_note": "Nothing to do.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-6", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=10)

    assert result.success is True
    assert result.steps_taken == 1
    assert len(result.steps) == 1
    assert result.steps[0].action is None


@pytest.mark.asyncio
async def test_fix_produces_step_screenshots(test_page_path: Path, artifacts_dir: Path):
    """Each step produces a numbered screenshot in the artifacts dir."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": "First action.",
            "action": {"action": "wait_ms", "ms": 50},
            "progress_note": "Step 1.",
        },
        {
            "status": "action",
            "reasoning": "Second action.",
            "action": {"action": "wait_ms", "ms": 50},
            "progress_note": "Step 2.",
        },
        {
            "status": "done",
            "reasoning": "Done.",
            "progress_note": "Finished.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-7", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=10)

    assert result.success is True
    # fix_step_001.png, fix_step_002.png, fix_step_003.png (done step), fix_done.png
    expected_screenshots = [
        artifacts_dir / "fix_step_001.png",
        artifacts_dir / "fix_step_002.png",
        artifacts_dir / "fix_step_003.png",
        artifacts_dir / "fix_done.png",
    ]
    for ss in expected_screenshots:
        assert ss.exists(), f"Missing screenshot: {ss}"


@pytest.mark.asyncio
async def test_fix_verifies_page_mutation(test_page_path: Path, artifacts_dir: Path):
    """The fix agent's actions actually mutate the page DOM."""
    scenario = _make_scenario(test_page_path)
    responses = [
        {
            "status": "action",
            "reasoning": "Fill the input with the correct value.",
            "action": {"action": "fill", "selector": "#name", "text": "new value"},
            "progress_note": "Filling input.",
        },
        {
            "status": "action",
            "reasoning": "Click Apply to trigger the fix.",
            "action": {"action": "click", "selector": "#apply"},
            "progress_note": "Clicking Apply.",
        },
        {
            "status": "done",
            "reasoning": "Status changed to fixed.",
            "progress_note": "Done.",
        },
    ]

    with _patch_gemini(responses):
        async with BrowserSession("fix-test-8", scenario, artifacts_dir, headless=True) as session:
            result = await fix(session, DIAGNOSIS, max_steps=10)

            # Verify the page was actually mutated
            input_value = await session.page.locator("#name").input_value()
            assert input_value == "new value"

            status_text = await session.page.locator("#status").text_content()
            assert status_text == "fixed!"

    assert result.success is True
