"""Step executor — runs a single setup-step dict against a Playwright Page.

Each step is a dict with an "action" key and action-specific parameters.
Supported actions:

    click       — click a CSS/text selector
    fill        — clear + type into an input
    type        — press keys (for keyboard shortcuts, Enter, etc.)
    select      — pick an <option> value from a <select>
    hover       — hover over an element
    navigate    — go to a URL
    wait        — wait for a selector to appear
    wait_ms     — sleep for N milliseconds
    screenshot  — take a named screenshot (saved to job dir)
    scroll      — scroll an element (or the page) by dx/dy pixels
"""

from __future__ import annotations

import logging
from pathlib import Path

from playwright.async_api import Page

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_MS = 15_000


async def execute_step(
    page: Page,
    step: dict,
    *,
    screenshot_dir: Path | None = None,
) -> Path | None:
    """Run one step. Returns a Path if the step produced a screenshot, else None."""
    action = step["action"]
    timeout = step.get("timeout_ms", _DEFAULT_TIMEOUT_MS)
    screenshot_path: Path | None = None

    logger.info("step: %s %s", action, {k: v for k, v in step.items() if k != "action"})

    if action == "click":
        locator = page.locator(step["selector"])
        if "index" in step:
            locator = locator.nth(step["index"])
        await locator.click(timeout=timeout)

    elif action == "fill":
        await page.locator(step["selector"]).fill(step["text"], timeout=timeout)

    elif action == "type":
        if "selector" in step:
            await page.locator(step["selector"]).press_sequentially(
                step["text"], delay=step.get("delay_ms", 50), timeout=timeout,
            )
        else:
            await page.keyboard.type(step["text"], delay=step.get("delay_ms", 50))

    elif action == "press":
        if "selector" in step:
            await page.locator(step["selector"]).press(step["key"], timeout=timeout)
        else:
            await page.keyboard.press(step["key"])

    elif action == "select":
        await page.locator(step["selector"]).select_option(
            step["value"], timeout=timeout,
        )

    elif action == "hover":
        await page.locator(step["selector"]).hover(timeout=timeout)

    elif action == "navigate":
        await page.goto(step["url"], wait_until=step.get("wait_until", "domcontentloaded"))

    elif action == "wait":
        await page.locator(step["selector"]).wait_for(
            state=step.get("state", "visible"), timeout=timeout,
        )

    elif action == "wait_ms":
        await page.wait_for_timeout(step["ms"])

    elif action == "scroll":
        dx = step.get("dx", 0)
        dy = step.get("dy", 0)
        if "selector" in step:
            await page.locator(step["selector"]).evaluate(
                f"el => el.scrollBy({dx}, {dy})"
            )
        else:
            await page.mouse.wheel(dx, dy)

    elif action == "screenshot":
        if screenshot_dir:
            name = step.get("name", "step")
            screenshot_path = screenshot_dir / f"{name}.png"
            await page.screenshot(path=str(screenshot_path), full_page=step.get("full_page", False))
            logger.info("screenshot saved: %s", screenshot_path)

    else:
        raise ValueError(f"Unknown step action: {action!r}")

    return screenshot_path


async def run_steps(
    page: Page,
    steps: list[dict],
    *,
    screenshot_dir: Path | None = None,
) -> list[Path]:
    """Execute a list of steps in order. Returns paths of any screenshots taken."""
    screenshots: list[Path] = []
    for i, step in enumerate(steps):
        logger.info("--- setup step %d/%d ---", i + 1, len(steps))
        result = await execute_step(page, step, screenshot_dir=screenshot_dir)
        if result:
            screenshots.append(result)
    return screenshots
