"""Day 2 smoke test — verifies the Playwright browser harness end-to-end.

Launches a browser against a local test page (no auth, no sandbox URL needed),
runs a sequence of setup steps, and checks that screenshots were produced.

Run:
    python -m pytest tests/test_browser_harness.py -v
"""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

import pytest

from backend.browser.actions import execute_step, run_steps
from backend.browser.session import BrowserSession


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

TEST_HTML = textwrap.dedent("""\
    <!DOCTYPE html>
    <html>
    <head><title>Fix GIF Test Page</title></head>
    <body>
        <h1 id="title">Fix GIF Harness Test</h1>
        <input id="name" type="text" placeholder="Enter name" />
        <button id="greet">Greet</button>
        <p id="output"></p>
        <select id="color">
            <option value="red">Red</option>
            <option value="blue">Blue</option>
            <option value="green">Green</option>
        </select>
        <script>
            document.getElementById("greet").addEventListener("click", () => {
                const name = document.getElementById("name").value;
                document.getElementById("output").textContent = "Hello, " + name + "!";
            });
        </script>
    </body>
    </html>
""")


@pytest.fixture()
def test_page_path(tmp_path: Path) -> Path:
    p = tmp_path / "test.html"
    p.write_text(TEST_HTML)
    return p


@pytest.fixture()
def artifacts_dir(tmp_path: Path) -> Path:
    d = tmp_path / "artifacts"
    d.mkdir()
    return d


def _make_scenario(html_path: Path) -> dict:
    """Build a fake scenario dict pointing at our local HTML file."""
    return {
        "id": "test_harness",
        "software": "test",
        "title": "Harness smoke test",
        "url": f"file://{html_path}",
        "auth_file": "backend/auth/nonexistent.json",
        "setup_steps": [
            {"action": "wait", "selector": "#title"},
            {"action": "screenshot", "name": "initial"},
            {"action": "fill", "selector": "#name", "text": "Fix GIF"},
            {"action": "click", "selector": "#greet"},
            {"action": "wait_ms", "ms": 300},
            {"action": "screenshot", "name": "after_greet"},
            {"action": "select", "selector": "#color", "value": "green"},
            {"action": "screenshot", "name": "after_select"},
        ],
        "fix_description": "Test scenario for harness verification.",
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_browser_session_lifecycle(test_page_path: Path, artifacts_dir: Path):
    """BrowserSession can launch, navigate, run steps, screenshot, and close."""
    scenario = _make_scenario(test_page_path)
    session = BrowserSession("test-job-1", scenario, artifacts_dir, headless=True)

    page = await session.launch()
    assert page is not None
    assert session.browser is not None
    assert session.context is not None

    screenshots = await session.run_setup()
    assert len(screenshots) >= 2

    for ss in screenshots:
        assert ss.exists()
        assert ss.stat().st_size > 0

    nav_screenshot = artifacts_dir / "after_navigate.png"
    assert nav_screenshot.exists()

    setup_screenshot = artifacts_dir / "after_setup.png"
    assert setup_screenshot.exists()

    await session.close()
    assert session.browser is None


@pytest.mark.asyncio
async def test_browser_session_context_manager(test_page_path: Path, artifacts_dir: Path):
    """The async context manager launches and cleans up correctly."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-2", scenario, artifacts_dir, headless=True) as session:
        assert session.page is not None
        title = await session.page.title()
        assert "Fix GIF" in title

    assert session.browser is None


@pytest.mark.asyncio
async def test_execute_step_fill_and_click(test_page_path: Path, artifacts_dir: Path):
    """Individual step execution works (fill + click + verify output)."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-3", scenario, artifacts_dir, headless=True) as session:
        page = session.page

        await execute_step(page, {"action": "fill", "selector": "#name", "text": "World"})
        await execute_step(page, {"action": "click", "selector": "#greet"})
        await execute_step(page, {"action": "wait_ms", "ms": 200})

        output_text = await page.locator("#output").text_content()
        assert output_text == "Hello, World!"


@pytest.mark.asyncio
async def test_execute_step_select(test_page_path: Path, artifacts_dir: Path):
    """Select option step works."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-4", scenario, artifacts_dir, headless=True) as session:
        page = session.page

        await execute_step(page, {"action": "select", "selector": "#color", "value": "blue"})
        selected = await page.locator("#color").input_value()
        assert selected == "blue"


@pytest.mark.asyncio
async def test_execute_step_hover(test_page_path: Path, artifacts_dir: Path):
    """Hover step doesn't raise."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-5", scenario, artifacts_dir, headless=True) as session:
        await execute_step(session.page, {"action": "hover", "selector": "#greet"})


@pytest.mark.asyncio
async def test_execute_step_press(test_page_path: Path, artifacts_dir: Path):
    """Keyboard press step works."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-6", scenario, artifacts_dir, headless=True) as session:
        await execute_step(session.page, {"action": "fill", "selector": "#name", "text": "Test"})
        await execute_step(session.page, {"action": "press", "selector": "#name", "key": "Enter"})


@pytest.mark.asyncio
async def test_execute_step_navigate(test_page_path: Path, artifacts_dir: Path):
    """Navigate step can go to a different URL."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-7", scenario, artifacts_dir, headless=True) as session:
        await execute_step(session.page, {
            "action": "navigate",
            "url": f"file://{test_page_path}",
        })
        title = await session.page.title()
        assert "Fix GIF" in title


@pytest.mark.asyncio
async def test_execute_step_scroll(test_page_path: Path, artifacts_dir: Path):
    """Scroll step doesn't raise."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-8", scenario, artifacts_dir, headless=True) as session:
        await execute_step(session.page, {"action": "scroll", "dy": 100})


@pytest.mark.asyncio
async def test_unknown_action_raises(test_page_path: Path, artifacts_dir: Path):
    """Unknown action type raises ValueError."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-9", scenario, artifacts_dir, headless=True) as session:
        with pytest.raises(ValueError, match="Unknown step action"):
            await execute_step(session.page, {"action": "teleport"})


@pytest.mark.asyncio
async def test_run_steps_returns_screenshots(test_page_path: Path, artifacts_dir: Path):
    """run_steps collects screenshot paths."""
    scenario = _make_scenario(test_page_path)

    async with BrowserSession("test-job-10", scenario, artifacts_dir, headless=True) as session:
        steps = [
            {"action": "screenshot", "name": "s1"},
            {"action": "wait_ms", "ms": 100},
            {"action": "screenshot", "name": "s2"},
        ]
        results = await run_steps(session.page, steps, screenshot_dir=artifacts_dir)
        assert len(results) == 2
        assert all(p.exists() for p in results)


@pytest.mark.asyncio
async def test_empty_setup_steps(test_page_path: Path, artifacts_dir: Path):
    """Scenario with empty setup_steps doesn't error."""
    scenario = _make_scenario(test_page_path)
    scenario["setup_steps"] = []

    async with BrowserSession("test-job-11", scenario, artifacts_dir, headless=True) as session:
        screenshots = await session.run_setup()
        assert screenshots == []
