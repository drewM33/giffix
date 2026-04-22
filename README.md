# Fix GIF

Drop a screenshot of a broken app, get back a short GIF showing how to fix it. Powered by Gemini, Playwright, FFmpeg, and on-chain USDC settlement on Arc.

> Status: **Day 4 — GIF rendering**. Stages 1–5 are real, on-chain settlement is not yet wired.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

cp .env.example .env
# edit .env and set GEMINI_API_KEY

uvicorn backend.main:app --reload --port 8000
```

## Running tests

```bash
# Browser harness tests (no API keys needed)
python -m pytest tests/test_browser_harness.py -v

# Fix agent tests (mocked Gemini — no API keys needed)
python -m pytest tests/test_fix_agent.py -v

# GIF/MP4 render tests (no API keys needed)
python -m pytest tests/test_render.py -v

# Full pipeline test (requires GEMINI_API_KEY + a test screenshot)
curl -F "screenshot=@./test_screenshots/sheets_vlookup.png" \
     -F "problem=VLOOKUP returns #N/A" \
     http://localhost:8000/api/fix
# → {"job_id":"<uuid>"}

curl http://localhost:8000/api/fix/<uuid>
# result.gif_url → /static/<uuid>/fix.gif
```

## Pipeline stages

| Stage | Day | Status |
|------:|----:|--------|
| 1. Diagnose (Gemini Flash) | 1 | real |
| 2. Route to canonical scenario | 1 | real |
| 3. Browser setup (Playwright) | 2 | real |
| 4. Fix loop (agentic Gemini) | 3 | real |
| 5. Render GIF / MP4 | 4 | real |
| 6. On-chain USDC payments (Circle/Arc) | 5 | not wired |

## Layout

```
backend/
  main.py             # FastAPI app
  pipeline.py         # Orchestrator + in-memory job store
  config.py           # env loader (Gemini + browser + render config)
  models.py           # Pydantic models (Diagnosis, Job, …)
  agents/
    diagnose.py       # Gemini Flash → structured Diagnosis
    fix.py            # Agentic fix loop — drives the browser via Gemini
  scenarios/
    registry.py       # The 5 canonical scenarios + setup_steps
  browser/
    session.py        # BrowserSession — Playwright lifecycle manager
    actions.py        # Step executor (click, fill, type, …)
  render/
    gif.py            # Stitch fix-step PNGs → animated GIF + optional MP4
  chain/              # Day 5
  auth/               # storage_state JSON per scenario (gitignored)
tests/
  test_browser_harness.py  # Day 2 smoke tests
  test_fix_agent.py        # Day 3 fix loop tests (mocked Gemini)
  test_render.py           # Day 4 GIF render tests
```

## Environment

See `.env.example`. Key variables:

- `GEMINI_API_KEY` — required for diagnosis and fix agents
- `BROWSER_HEADLESS`, `BROWSER_SLOW_MO` — browser control
- `GIF_FRAME_DURATION_MS`, `GIF_LAST_FRAME_HOLD_MS`, `GIF_MAX_WIDTH` — GIF tuning
- `RENDER_MP4` — set to `false` to skip MP4 (requires ffmpeg on PATH)
