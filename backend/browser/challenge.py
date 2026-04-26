"""Bot-challenge detection (Cloudflare, Turnstile, hCaptcha, reCAPTCHA).

Headless automation routinely trips bot defenses on real-world sites. When
that happens, the fix agent will see a "Verify you are human" page instead
of the actual app and waste all its steps trying to click a checkbox that
lives in a cross-origin iframe.

This module provides two functions:

- ``detect_bot_challenge(page)`` — sync-ish probe that returns a short
  description string (e.g. ``"Cloudflare Turnstile"``) when the current
  page looks like a challenge, or ``None`` otherwise.
- ``wait_for_challenge_clear(page, timeout_ms)`` — async polling helper
  that blocks while a challenge is on screen, giving a real human in the
  headed browser window time to solve it. Returns True if the challenge
  cleared, False on timeout.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Awaitable

from playwright.async_api import Page

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Detection signals — combined for high precision
# ---------------------------------------------------------------------------

# URL patterns that are unambiguously challenge endpoints.
_URL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"/cdn-cgi/challenge-platform/", re.I),
    re.compile(r"/cdn-cgi/l/chk_jschl", re.I),
    re.compile(r"://challenges\.cloudflare\.com/", re.I),
    re.compile(r"://hcaptcha\.com/", re.I),
    re.compile(r"://(www\.)?google\.com/recaptcha/", re.I),
)

# Page <title> substrings (case-insensitive).
_TITLE_NEEDLES: tuple[str, ...] = (
    "just a moment",
    "attention required",
    "please wait",
    "checking your browser",
    "security verification",
    "performing security verification",
    "captcha",
)

# Body/text needles. We keep the list short and specific so we don't false
# positive on apps that legitimately use the word "verify".
_TEXT_NEEDLES: tuple[str, ...] = (
    "performing security verification",
    "verify you are human",
    "checking your browser before",
    "ray id:",
    "needs to review the security of your connection",
    "this site is protected by hcaptcha",
    "i'm not a robot",
)

# Iframe src patterns that indicate an embedded challenge widget.
_IFRAME_SRC_NEEDLES: tuple[str, ...] = (
    "challenges.cloudflare.com",
    "hcaptcha.com",
    "google.com/recaptcha",
    "recaptcha.net",
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def detect_bot_challenge(page: Page) -> str | None:
    """Return a short description of the challenge on screen, or None."""
    # Defensive: a closed/navigating page can throw.
    try:
        url = page.url or ""
    except Exception:  # noqa: BLE001
        return None

    for pat in _URL_PATTERNS:
        if pat.search(url):
            return _label_from_url(url)

    # Title check
    try:
        title = (await page.title()) or ""
    except Exception:  # noqa: BLE001
        title = ""
    title_lower = title.lower()
    for needle in _TITLE_NEEDLES:
        if needle in title_lower:
            return _label_from_title(title)

    # Body text check (cheap, capped to a small slice of textContent)
    try:
        text_sample = await page.evaluate(
            "() => (document.body && document.body.innerText || '').slice(0, 4000).toLowerCase()"
        )
    except Exception:  # noqa: BLE001
        text_sample = ""
    if text_sample:
        for needle in _TEXT_NEEDLES:
            if needle in text_sample:
                return _label_from_text(needle)

    # Iframe check — common for embedded Turnstile / hCaptcha / reCAPTCHA
    try:
        iframe_srcs: list[str] = await page.evaluate(
            "() => Array.from(document.querySelectorAll('iframe')).map(i => i.src || '')"
        )
    except Exception:  # noqa: BLE001
        iframe_srcs = []
    for src in iframe_srcs:
        src_lower = src.lower()
        for needle in _IFRAME_SRC_NEEDLES:
            if needle in src_lower:
                return _label_from_iframe(needle)

    return None


async def wait_for_challenge_clear(
    page: Page,
    *,
    timeout_ms: int,
    poll_ms: int = 1500,
    on_first_detect: "Awaitable[None] | None" = None,
) -> bool:
    """Poll until no challenge is detected, or until ``timeout_ms`` elapses.

    Returns True if the page cleared (no challenge on screen), False on
    timeout. ``on_first_detect`` (optional) is awaited the first time a
    challenge is observed — useful for emitting a one-time UI message.
    """
    deadline_ms = max(1000, timeout_ms)
    waited = 0
    notified = False

    while waited < deadline_ms:
        challenge = await detect_bot_challenge(page)
        if challenge is None:
            if waited > 0:
                logger.info("bot challenge cleared after %dms", waited)
            return True

        if not notified:
            notified = True
            logger.warning(
                "bot challenge detected: %s — waiting up to %ds for it to clear",
                challenge, deadline_ms // 1000,
            )
            if on_first_detect is not None:
                try:
                    await on_first_detect
                except Exception:  # noqa: BLE001
                    logger.exception("on_first_detect callback failed")

        await asyncio.sleep(poll_ms / 1000)
        waited += poll_ms

    final = await detect_bot_challenge(page)
    if final is None:
        return True
    logger.error("bot challenge still on screen after %dms: %s", deadline_ms, final)
    return False


# ---------------------------------------------------------------------------
# Helpers — produce friendly labels
# ---------------------------------------------------------------------------


def _label_from_url(url: str) -> str:
    if "challenges.cloudflare.com" in url or "/cdn-cgi/challenge-platform/" in url:
        return "Cloudflare challenge"
    if "hcaptcha.com" in url:
        return "hCaptcha"
    if "/recaptcha/" in url:
        return "reCAPTCHA"
    return "bot challenge"


def _label_from_title(title: str) -> str:
    t = title.lower()
    if "cloudflare" in t or "attention required" in t or "just a moment" in t:
        return "Cloudflare challenge"
    if "captcha" in t:
        return "CAPTCHA"
    return "bot challenge"


def _label_from_text(needle: str) -> str:
    if "ray id" in needle or "cloudflare" in needle:
        return "Cloudflare challenge"
    if "hcaptcha" in needle:
        return "hCaptcha"
    if "i'm not a robot" in needle:
        return "reCAPTCHA"
    return "bot challenge"


def _label_from_iframe(needle: str) -> str:
    if "cloudflare" in needle:
        return "Cloudflare Turnstile"
    if "hcaptcha" in needle:
        return "hCaptcha"
    if "recaptcha" in needle:
        return "reCAPTCHA"
    return "bot challenge"
