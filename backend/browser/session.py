"""Browser session manager — launches Playwright, loads auth, runs setup steps.

Usage (inside the pipeline):

    session = BrowserSession(job_id, scenario, job_artifacts_dir)
    await session.launch()
    screenshots = await session.run_setup()
    # … Day 3 fix agent uses session.page …
    await session.close()

The session keeps the browser open between setup and fix so the fix agent
(Day 3) can drive the same page.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from playwright.async_api import async_playwright, Browser, BrowserContext, Page

from backend.browser.actions import run_steps

if TYPE_CHECKING:
    from backend.scenarios.registry import Scenario

logger = logging.getLogger(__name__)


class BrowserSession:
    """Manages a single Playwright browser lifecycle for one job."""

    def __init__(
        self,
        job_id: str,
        scenario: "Scenario",
        artifacts_dir: Path,
        *,
        headless: bool = True,
        slow_mo: int = 0,
        viewport: dict | None = None,
    ):
        self.job_id = job_id
        self.scenario = scenario
        self.artifacts_dir = artifacts_dir
        self.headless = headless
        self.slow_mo = slow_mo
        self.viewport = viewport or {"width": 1280, "height": 800}

        self._pw = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def launch(self) -> Page:
        """Start browser, load auth state (if available), and navigate to the
        scenario URL. Returns the Page for downstream callers."""
        self._pw = await async_playwright().start()
        self.browser = await self._pw.chromium.launch(
            headless=self.headless,
            slow_mo=self.slow_mo,
        )

        context_kwargs: dict = {
            "viewport": self.viewport,
            "ignore_https_errors": True,
        }
        auth_path = Path(self.scenario["auth_file"])
        if auth_path.exists():
            context_kwargs["storage_state"] = str(auth_path)
            logger.info("[%s] loading auth state from %s", self.job_id, auth_path)
        else:
            logger.warning(
                "[%s] auth file %s not found — launching without auth",
                self.job_id,
                auth_path,
            )

        self.context = await self.browser.new_context(**context_kwargs)
        self.page = await self.context.new_page()

        url = self.scenario["url"]
        logger.info("[%s] navigating to %s", self.job_id, url)
        await self.page.goto(url, wait_until="domcontentloaded")

        await self._screenshot("after_navigate")
        return self.page

    async def run_setup(self) -> list[Path]:
        """Execute the scenario's setup_steps and return any screenshot paths."""
        if self.page is None:
            raise RuntimeError("call launch() before run_setup()")

        steps = self.scenario.get("setup_steps", [])
        if not steps:
            logger.info("[%s] no setup steps for scenario %s", self.job_id, self.scenario["id"])
            return []

        logger.info("[%s] running %d setup steps", self.job_id, len(steps))
        screenshots = await run_steps(
            self.page,
            steps,
            screenshot_dir=self.artifacts_dir,
        )

        await self._screenshot("after_setup")
        return screenshots

    async def close(self) -> None:
        """Tear down browser. Safe to call multiple times."""
        if self.context:
            try:
                await self.context.close()
            except Exception:  # noqa: BLE001
                pass
            self.context = None
            self.page = None
        if self.browser:
            try:
                await self.browser.close()
            except Exception:  # noqa: BLE001
                pass
            self.browser = None
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None
        logger.info("[%s] browser session closed", self.job_id)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def screenshot(self, name: str) -> Path:
        """Public screenshot helper — saves to artifacts_dir."""
        return await self._screenshot(name)

    async def _screenshot(self, name: str) -> Path:
        if self.page is None:
            raise RuntimeError("no active page for screenshot")
        path = self.artifacts_dir / f"{name}.png"
        await self.page.screenshot(path=str(path))
        logger.info("[%s] screenshot: %s", self.job_id, path)
        return path

    async def save_auth_state(self, path: str | Path | None = None) -> Path:
        """Persist cookies + localStorage so future runs skip login.

        Useful for one-time manual auth: launch headed, log in by hand,
        then call save_auth_state() to write the JSON file.
        """
        if self.context is None:
            raise RuntimeError("no active context")
        dest = Path(path) if path else Path(self.scenario["auth_file"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        await self.context.storage_state(path=str(dest))
        logger.info("[%s] auth state saved to %s", self.job_id, dest)
        return dest

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "BrowserSession":
        await self.launch()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()
