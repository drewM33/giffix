# Fix GIF

Drop a screenshot of a broken app, get back a short GIF showing how to fix it. Powered by Gemini, Playwright, FFmpeg, and on-chain USDC settlement on Arc.

> Status: **Day 2 — Playwright browser harness**. Stages 1–3 are real, stages 4–5 are stubs.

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

## Day 2 verification

```bash
# Run the browser harness test suite (no API keys or sandbox URLs needed)
python -m pytest tests/test_browser_harness.py -v

# Full pipeline test (requires GEMINI_API_KEY + a test screenshot)
curl -F "screenshot=@./test_screenshots/test_sheets.png" \
     -F "problem=VLOOKUP returns #N/A" \
     http://localhost:8000/api/fix
# → {"job_id":"<uuid>"}

curl http://localhost:8000/api/fix/<uuid>
# status should reach "done"; check /tmp/fixgif/<uuid>/ for screenshots
```

Day 2 passes when:

1. `python -m pytest tests/test_browser_harness.py -v` — all 11 tests pass.
2. `BrowserSession` launches Chromium, navigates, and produces screenshots in the artifacts dir.
3. Every action type (`click`, `fill`, `type`, `press`, `select`, `hover`, `navigate`, `wait`, `wait_ms`, `scroll`, `screenshot`) executes without error.
4. Setup steps run in sequence and screenshot paths are collected.
5. The pipeline's Stage 3 creates a real `BrowserSession`, calls `launch()` + `run_setup()`, and stores screenshots in the job directory.
6. Auth state files are loaded when present, skipped with a warning when absent.
7. The browser session is cleaned up in the `finally` block after the pipeline finishes.

## Pipeline stages

| Stage | Day | Status |
|------:|----:|--------|
| 1. Diagnose (Gemini Flash) | 1 | ✅ real |
| 2. Route to canonical scenario | 1 | ✅ real |
| 3. Browser setup (Playwright) | 2 | ✅ real |
| 4. Fix loop (Computer Use) | 3 | stub |
| 5. Render GIF (FFmpeg) | 4 | stub |
| 6. On-chain USDC payments (Circle/Arc) | 5 | not wired |

## Layout

```
backend/
  main.py             # FastAPI app
  pipeline.py         # Orchestrator + in-memory job store
  config.py           # env loader (Gemini + browser config)
  models.py           # Pydantic models (Diagnosis, Job, …)
  agents/
    diagnose.py       # Gemini Flash → structured Diagnosis
  scenarios/
    registry.py       # The 5 canonical scenarios + setup_steps
  browser/
    __init__.py
    session.py        # BrowserSession — Playwright lifecycle manager
    actions.py        # Step executor (click, fill, type, …)
  chain/              # Day 5
  render/             # Day 4
  auth/               # storage_state JSON per scenario (gitignored)
tests/
  test_browser_harness.py  # Day 2 smoke tests (11 tests)
frontend/
  fix-gif-widget.html # Existing widget — wired up on Day 4
```

## Environment

See `.env.example`. Day 1 needs `GEMINI_API_KEY`. Day 2 adds optional `BROWSER_*` vars.
