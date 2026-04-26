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
from backend.browser.challenge import detect_bot_challenge, wait_for_challenge_clear

if TYPE_CHECKING:
    from backend.scenarios.registry import Scenario

logger = logging.getLogger(__name__)


# A realistic Chrome UA on macOS, kept in sync with what desktop Chrome ships.
# Defeats the most common "is this HeadlessChrome?" sniff.
_REAL_CHROME_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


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
        record_video: bool = True,
        challenge_pause_ms: int = 0,
    ):
        self.job_id = job_id
        self.scenario = scenario
        self.artifacts_dir = artifacts_dir
        self.headless = headless
        self.slow_mo = slow_mo
        self.viewport = viewport or {"width": 1280, "height": 800}
        self.record_video = record_video
        # Time we'll pause for a real human to solve a Cloudflare / hCaptcha /
        # reCAPTCHA challenge in the headed browser window. 0 disables the
        # pause and turns detection into a fail-loud signal.
        self.challenge_pause_ms = challenge_pause_ms

        self._pw = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self.video_path: Path | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def launch(self) -> Page:
        """Start browser, load auth state (if available), and navigate to the
        scenario URL. Returns the Page for downstream callers.

        Drops the ``--enable-automation`` flag and uses a real Chrome
        user-agent string so we look less like a bot. If the scenario URL
        leads to a known bot challenge (Cloudflare, Turnstile, hCaptcha,
        reCAPTCHA), we pause for ``challenge_pause_ms`` to let a human in
        the headed window click through, then fail loud if the challenge
        is still on screen.
        """
        self._pw = await async_playwright().start()
        self.browser = await self._pw.chromium.launch(
            headless=self.headless,
            slow_mo=self.slow_mo,
            # Anti-detection hygiene: don't advertise we're a webdriver.
            args=["--disable-blink-features=AutomationControlled"],
            ignore_default_args=["--enable-automation"],
        )

        context_kwargs: dict = {
            "viewport": self.viewport,
            "ignore_https_errors": True,
            "user_agent": _REAL_CHROME_UA,
        }
        if self.record_video:
            self.artifacts_dir.mkdir(parents=True, exist_ok=True)
            context_kwargs["record_video_dir"] = str(self.artifacts_dir)
            context_kwargs["record_video_size"] = self.viewport
        auth_file = self.scenario.get("auth_file", "")
        if auth_file:
            auth_path = Path(auth_file)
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

        url = self.scenario.get("url", "")
        if url and url.startswith(("http://", "https://", "file://")):
            logger.info("[%s] navigating to %s", self.job_id, url)
            await self.page.goto(url, wait_until="domcontentloaded")
            await self._handle_bot_challenge(stage="after_navigate")
        else:
            if url:
                logger.warning("[%s] ignoring invalid URL: %s", self.job_id, url)
            logger.info("[%s] no valid URL in scenario — browser opened to blank page", self.job_id)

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

        await self._handle_bot_challenge(stage="after_setup")
        await self._screenshot("after_setup")
        return screenshots

    async def _handle_bot_challenge(self, *, stage: str) -> None:
        """If the page is on a bot challenge, pause for it to clear or fail loud.

        Headed mode + nonzero ``challenge_pause_ms`` lets the user solve it
        manually. If the challenge is still on screen after the pause (or
        we're in headless mode where no human can click), raise so the
        pipeline can surface a clear error instead of wasting fix steps on
        a checkbox that lives in a cross-origin iframe.
        """
        if self.page is None:
            return

        challenge = await detect_bot_challenge(self.page)
        if challenge is None:
            return

        await self._screenshot(f"challenge_{stage}")

        if self.challenge_pause_ms <= 0 or self.headless:
            raise RuntimeError(
                f"{challenge} blocked the agent at the {stage} stage. "
                f"This site uses a bot defense that we can't bypass. "
                f"Re-run with BROWSER_HEADLESS=false (and a non-zero "
                f"CHALLENGE_PAUSE_MS) so you can solve the challenge in "
                f"the browser window before the agent continues."
            )

        logger.warning(
            "[%s] %s detected at %s — pausing up to %ds for manual solve",
            self.job_id, challenge, stage, self.challenge_pause_ms // 1000,
        )
        cleared = await wait_for_challenge_clear(
            self.page, timeout_ms=self.challenge_pause_ms,
        )
        if not cleared:
            raise RuntimeError(
                f"{challenge} was still on screen after waiting "
                f"{self.challenge_pause_ms // 1000}s for it to be solved. "
                f"Re-run and click the verification widget in time, or use "
                f"a different starting URL that doesn't trigger one."
            )
        await self._screenshot(f"challenge_{stage}_cleared")

    async def close(self) -> None:
        """Tear down browser. Safe to call multiple times.

        If video recording was enabled, the .webm is saved to
        ``artifacts_dir / "session.webm"`` after the context closes.
        """
        page_video = None
        if self.record_video and self.page is not None:
            try:
                page_video = self.page.video
            except Exception:  # noqa: BLE001
                page_video = None

        if self.context:
            try:
                await self.context.close()
            except Exception:  # noqa: BLE001
                pass
            self.context = None
            self.page = None

        if page_video is not None:
            try:
                target = self.artifacts_dir / "session.webm"
                await page_video.save_as(str(target))
                self.video_path = target
                logger.info("[%s] saved session video: %s", self.job_id, target)
            except Exception:  # noqa: BLE001
                logger.exception("[%s] failed to save session video", self.job_id)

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

        # Clean up any orphan .webm files Playwright might have left behind
        # (e.g. from save_as it copies, leaving the original temp file).
        if self.record_video:
            try:
                target = self.artifacts_dir / "session.webm"
                for webm in self.artifacts_dir.glob("*.webm"):
                    if webm.resolve() != target.resolve():
                        webm.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass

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
