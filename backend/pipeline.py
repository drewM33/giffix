"""Pipeline orchestrator.

Day 1: stage 1 (diagnose) and stage 2 (route) are real.
Day 2: stage 3 (browser setup) is real — Playwright launches, loads auth,
       and runs the scenario's setup_steps.
Day 3: stage 4 (fix loop) is real — the fix agent drives the page.
Day 4: stage 5 (render) is real — stitches fix screenshots into GIF / MP4.
Day 5: stage 6 (settle) is real — USDC transfer via Circle Programmable Wallets.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict

from backend.agents.diagnose import diagnose
from backend.agents.fix import fix
from backend.browser.session import BrowserSession
from backend.chain.settlement import settle
from backend.render.gif import render
from backend.config import (
    BROWSER_HEADLESS,
    BROWSER_SLOW_MO,
    BROWSER_VIEWPORT_H,
    BROWSER_VIEWPORT_W,
    CHALLENGE_PAUSE_MS,
    SETTLE_AMOUNT_USDC,
    job_dir,
)
from backend.models import Diagnosis, Job, JobProgress, JobResult, JobStatus
from backend.scenarios.registry import SCENARIOS, lookup_by_app

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Routing safety net — refuse to produce blank GIFs for un-automatable issues
# ---------------------------------------------------------------------------

# Apps whose "fix" lives in the browser/OS chrome (toolbars, native menus,
# system preferences, file explorers, IDEs). Playwright drives webpage
# content only, so any of these would just produce a blank/about:blank
# recording. Better to fail loud than to render a white GIF.
_UNAUTOMATABLE_APPS: frozenset[str] = frozenset({
    "google chrome", "chrome", "chromium", "safari", "firefox",
    "microsoft edge", "edge", "brave", "opera", "browser", "web browser",
    "macos", "mac os", "mac os x", "osx", "windows", "windows 10",
    "windows 11", "linux", "ubuntu", "operating system",
    "finder", "file explorer", "explorer",
    "terminal", "iterm", "iterm2",
    "vs code", "visual studio code", "xcode", "intellij", "pycharm",
    "spotlight", "system preferences", "system settings",
})

# If the diagnosed fix mentions any of these phrases, we're probably being
# asked to drive the browser/OS chrome.
_UNAUTOMATABLE_FIX_KEYWORDS: tuple[str, ...] = (
    "browser toolbar", "chrome toolbar", "extensions toolbar",
    "address bar", "url bar",
    "right-click on the desktop", "system tray", "menu bar",
    "task bar", "taskbar", "start menu", "dock",
    "system preferences", "system settings",
)


def _unautomatable_reason(diagnosis: Diagnosis) -> str | None:
    """Return a human-readable refusal message, or None if we can attempt the fix.

    Specific guidance (e.g. extension removal) is checked first so the user
    gets the most actionable advice.
    """
    app = (diagnosis.detected_app or "").strip().lower()
    fix_text = (diagnosis.fix_steps or "").lower() + " " + (diagnosis.fix_intent or "").lower()

    # Most actionable check first: browser extension removal — point them at
    # chrome://extensions/ which they can use directly.
    if "extension" in fix_text and ("remove" in fix_text or "uninstall" in fix_text):
        return (
            "Removing browser extensions happens in Chrome's native UI, which "
            "we can't auto-record. Open chrome://extensions/ in your browser "
            "and click 'Remove' on the extension you want to uninstall."
        )

    for kw in _UNAUTOMATABLE_FIX_KEYWORDS:
        if kw in fix_text:
            return (
                f"This fix lives in the browser/OS chrome ({kw!r}), which we "
                f"can't auto-record. Try a problem that happens inside a "
                f"webpage instead."
            )

    if app in _UNAUTOMATABLE_APPS:
        return (
            f"We can't auto-record a fix for {diagnosis.detected_app}. "
            f"Its UI lives in the browser/OS chrome (toolbars, native menus, "
            f"system settings) which we can't drive in an automated browser. "
            f"Try a problem inside a webpage — like Google Sheets, Notion, "
            f"Gmail, or Slack."
        )

    return None


# In-memory job store. Single-process only; fine for hackathon.
_JOBS: Dict[str, Job] = {}

# Keep browser sessions alive so the Day 3 fix agent can drive the same page.
_SESSIONS: Dict[str, BrowserSession] = {}


def _set(job_id: str, *, status: JobStatus, percent: int, message: str = "") -> None:
    job = _JOBS[job_id]
    job.status = status
    job.progress.stage = status
    job.progress.percent = percent
    job.progress.message = message
    logger.info("[%s] %s (%d%%) %s", job_id, status.value, percent, message)


def create_job(job_id: str) -> Job:
    job = Job(job_id=job_id)
    _JOBS[job_id] = job
    return job


def get_status(job_id: str) -> dict:
    job = _JOBS.get(job_id)
    if not job:
        return {"job_id": job_id, "status": "unknown", "error": "no such job"}
    return job.model_dump()


def get_session(job_id: str) -> BrowserSession | None:
    """Retrieve the live BrowserSession for a job (used by the Day 3 fix agent)."""
    return _SESSIONS.get(job_id)


async def run_pipeline(
    job_id: str,
    screenshot_path: str,
    problem: str,
    app_hint: str = "",
) -> None:
    """Background task — runs the full pipeline end-to-end."""
    if job_id not in _JOBS:
        create_job(job_id)

    session: BrowserSession | None = None

    try:
        # --- Stage 1: diagnose ---
        _set(job_id, status=JobStatus.DIAGNOSING, percent=10, message="Looking at the screenshot…")
        diagnosis = await diagnose(screenshot_path, problem, app_hint=app_hint)
        _JOBS[job_id].result.diagnosis = diagnosis
        logger.info("[%s] diagnosis: %s", job_id, diagnosis.model_dump())

        # --- Stage 2: route — build scenario from diagnosis ---
        _set(job_id, status=JobStatus.ROUTING, percent=20, message=f"Detected: {diagnosis.detected_app}")

        known = lookup_by_app(diagnosis.detected_app)
        if known:
            scenario = known
            logger.info("[%s] matched known scenario: %s", job_id, scenario["id"])
        else:
            # Refuse to produce a blank GIF for un-automatable surfaces
            # (browser chrome, OS settings, native menus, etc.).
            refusal = _unautomatable_reason(diagnosis)
            if refusal:
                logger.warning("[%s] refusing un-automatable fix: %s", job_id, refusal)
                raise RuntimeError(refusal)

            raw_url = diagnosis.detected_url or app_hint or ""
            url = raw_url if raw_url.startswith(("http://", "https://")) else ""
            if not url:
                # No URL means we'd open about:blank and screenshot nothing.
                # That's the bug that produced the white GIF — fail loud instead.
                raise RuntimeError(
                    f"We need a URL to reproduce this fix for "
                    f"{diagnosis.detected_app}, but couldn't find one. "
                    f"Re-submit and paste the page's URL in the "
                    f"'App name or website URL' field."
                )

            scenario = {
                "id": "dynamic",
                "software": diagnosis.detected_app.lower().replace(" ", "_"),
                "title": f"Fix: {diagnosis.detected_app}",
                "url": url,
                "auth_file": "",
                "setup_steps": [],
                "fix_description": diagnosis.fix_steps,
            }
            logger.info("[%s] dynamic scenario for %s (url=%s)", job_id, diagnosis.detected_app, url)
        await asyncio.sleep(0.1)

        # --- Stage 3: browser setup ---
        _set(job_id, status=JobStatus.SETUP, percent=30, message=f"Launching browser: {scenario['title']}")

        artifacts = job_dir(job_id)
        session = BrowserSession(
            job_id=job_id,
            scenario=scenario,
            artifacts_dir=artifacts,
            headless=BROWSER_HEADLESS,
            slow_mo=BROWSER_SLOW_MO,
            viewport={"width": BROWSER_VIEWPORT_W, "height": BROWSER_VIEWPORT_H},
            challenge_pause_ms=CHALLENGE_PAUSE_MS,
        )
        await session.launch()
        _set(job_id, status=JobStatus.SETUP, percent=40, message="Running setup steps…")

        setup_screenshots = await session.run_setup()
        logger.info("[%s] setup produced %d screenshots", job_id, len(setup_screenshots))

        # Stash session so Day 3 fix agent can pick it up
        _SESSIONS[job_id] = session
        _set(job_id, status=JobStatus.SETUP, percent=50, message="Browser ready for fix agent.")

        # --- Stage 4: fix loop (REAL — Day 3) ---
        _set(job_id, status=JobStatus.FIXING, percent=55, message="Agent is fixing the issue…")
        fix_result = await fix(session, diagnosis)
        logger.info(
            "[%s] fix agent finished: success=%s steps=%d",
            job_id, fix_result.success, fix_result.steps_taken,
        )

        # If the fix didn't actually complete, fail loud — don't render a
        # GIF that misleads the user into thinking the fix worked.
        if not fix_result.success:
            err = fix_result.error or (
                f"Fix agent didn't complete in {fix_result.steps_taken} steps."
            )
            raise RuntimeError(f"Fix incomplete: {err}")

        _set(
            job_id,
            status=JobStatus.FIXING,
            percent=80,
            message=f"Fix complete after {fix_result.steps_taken} steps.",
        )

        # --- Stage 5: render GIF / MP4 (REAL — Day 4) ---
        _set(job_id, status=JobStatus.RENDERING, percent=85, message="Rendering GIF…")
        render_result = await render(artifacts, job_id)

        gif_url: str | None = None
        mp4_url: str | None = None
        duration_sec: float | None = None

        if render_result:
            gif_url = f"/static/{job_id}/{render_result.gif_path.name}"
            if render_result.mp4_path:
                mp4_url = f"/static/{job_id}/{render_result.mp4_path.name}"
            duration_sec = render_result.duration_sec
            _set(
                job_id,
                status=JobStatus.RENDERING,
                percent=95,
                message=f"Rendered {render_result.frame_count} frames → {duration_sec:.1f}s GIF.",
            )
        else:
            _set(job_id, status=JobStatus.RENDERING, percent=95, message="No frames to render.")

        # --- Stage 6: on-chain settlement (REAL — Day 5) ---
        _set(job_id, status=JobStatus.SETTLING, percent=97, message="Settling on-chain…")
        cost_usdc: float | None = None
        tx_hash: str | None = None
        blockchain: str | None = None

        settlement = await settle(job_id, SETTLE_AMOUNT_USDC)
        if settlement:
            cost_usdc = float(settlement.amount_usdc)
            tx_hash = settlement.tx_hash
            blockchain = settlement.blockchain
            _JOBS[job_id].progress.txns = 1
            _set(
                job_id,
                status=JobStatus.SETTLING,
                percent=99,
                message=f"Settled {cost_usdc} USDC on {blockchain}.",
            )
        else:
            _set(job_id, status=JobStatus.SETTLING, percent=99, message="Settlement skipped.")

        # --- Done ---
        _JOBS[job_id].result = JobResult(
            gif_url=gif_url,
            mp4_url=mp4_url,
            duration_sec=duration_sec,
            cost_usdc=cost_usdc,
            tx_hash=tx_hash,
            blockchain=blockchain,
            diagnosis=diagnosis,
        )
        _set(job_id, status=JobStatus.DONE, percent=100, message="Done.")
        _JOBS[job_id].status = JobStatus.DONE

    except Exception as e:  # noqa: BLE001
        logger.exception("[%s] pipeline failed", job_id)
        _JOBS[job_id].status = JobStatus.ERROR
        _JOBS[job_id].error = str(e)
        _JOBS[job_id].progress.message = f"error: {e}"

    finally:
        # Clean up: close browser and remove session reference.
        _SESSIONS.pop(job_id, None)
        if session:
            await session.close()
