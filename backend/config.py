"""Centralized configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


# --- Gemini ---
GEMINI_API_KEY: str | None = os.getenv("GEMINI_API_KEY")
GEMINI_DIAGNOSE_MODEL: str = os.getenv("GEMINI_DIAGNOSE_MODEL", "gemini-2.5-flash")
GEMINI_FIX_MODEL: str = os.getenv("GEMINI_FIX_MODEL", "gemini-2.5-flash")

# --- Fix agent (Day 3) ---
FIX_MAX_STEPS: int = int(os.getenv("FIX_MAX_STEPS", "15"))

# --- Browser harness (Day 2) ---
# Default to a visible window so the user can solve bot challenges
# (Cloudflare / Turnstile / hCaptcha) when they appear. Set
# BROWSER_HEADLESS=true for CI / unattended runs.
BROWSER_HEADLESS: bool = os.getenv("BROWSER_HEADLESS", "false").lower() in ("true", "1", "yes")
BROWSER_SLOW_MO: int = int(os.getenv("BROWSER_SLOW_MO", "0"))
BROWSER_VIEWPORT_W: int = int(os.getenv("BROWSER_VIEWPORT_W", "1280"))
BROWSER_VIEWPORT_H: int = int(os.getenv("BROWSER_VIEWPORT_H", "800"))
# How long to pause for a human to solve a bot challenge in the headed
# browser window before failing loud. 0 disables the pause entirely
# (any detected challenge becomes an immediate error).
CHALLENGE_PAUSE_MS: int = int(os.getenv("CHALLENGE_PAUSE_MS", "60000"))

# --- GIF / MP4 rendering (Day 4) ---
GIF_FRAME_DURATION_MS: int = int(os.getenv("GIF_FRAME_DURATION_MS", "800"))
GIF_LAST_FRAME_HOLD_MS: int = int(os.getenv("GIF_LAST_FRAME_HOLD_MS", "2000"))
GIF_MAX_WIDTH: int = int(os.getenv("GIF_MAX_WIDTH", "960"))
RENDER_MP4: bool = os.getenv("RENDER_MP4", "true").lower() in ("true", "1", "yes")

# --- On-chain settlement (Day 5) ---
CIRCLE_API_KEY: str | None = os.getenv("CIRCLE_API_KEY")
CIRCLE_ENTITY_SECRET: str | None = os.getenv("CIRCLE_ENTITY_SECRET")
CIRCLE_COMPANY_WALLET_ID: str | None = os.getenv("CIRCLE_COMPANY_WALLET_ID")
CIRCLE_PAYOUT_ADDRESS: str | None = os.getenv("CIRCLE_PAYOUT_ADDRESS")
CIRCLE_USDC_TOKEN_ID: str | None = os.getenv("CIRCLE_USDC_TOKEN_ID")
SETTLE_AMOUNT_USDC: str = os.getenv("SETTLE_AMOUNT_USDC", "0.01")
SETTLE_ENABLED: bool = os.getenv("SETTLE_ENABLED", "false").lower() in ("true", "1", "yes")

# --- Storage ---
STORAGE_DIR: Path = Path(os.getenv("FIXGIF_STORAGE_DIR", "/tmp/fixgif"))
STORAGE_DIR.mkdir(parents=True, exist_ok=True)


def job_dir(job_id: str) -> Path:
    """Per-job artifact directory. Created on demand."""
    d = STORAGE_DIR / job_id
    d.mkdir(parents=True, exist_ok=True)
    return d
