# Fix GIF

Drop a screenshot of a broken app, get back a short GIF showing how to fix it. Powered by Gemini, Playwright, Pillow, and on-chain USDC settlement via Circle.

> Status: **Day 5 complete**. All 6 pipeline stages are real. Frontend widget included.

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

Then open `frontend/index.html` in your browser (or serve it any way you like). The widget talks to the API at `http://localhost:8000`.

## Frontend

`frontend/index.html` is a self-contained single-page widget. No build step, no dependencies.

- Drag-and-drop or click to upload a screenshot
- Describe the problem in the text field
- Watch real-time progress through all 6 pipeline stages
- View the resulting animated GIF with download links
- Shows diagnosis, cost, and on-chain transaction details

## Running tests

```bash
# All tests (no API keys needed)
python -m pytest tests/ -v

# Individual suites
python -m pytest tests/test_browser_harness.py -v   # Day 2
python -m pytest tests/test_fix_agent.py -v          # Day 3
python -m pytest tests/test_render.py -v             # Day 4
python -m pytest tests/test_settlement.py -v         # Day 5

# Full pipeline test (requires GEMINI_API_KEY + a test screenshot)
curl -F "screenshot=@./test_screenshots/sheets_vlookup.png" \
     -F "problem=VLOOKUP returns #N/A" \
     http://localhost:8000/api/fix
# -> {"job_id":"<uuid>"}

curl http://localhost:8000/api/fix/<uuid>
# result.gif_url -> /static/<uuid>/fix.gif
```

## Pipeline stages

| Stage | Day | Status |
|------:|----:|--------|
| 1. Diagnose (Gemini Flash) | 1 | real |
| 2. Route to canonical scenario | 1 | real |
| 3. Browser setup (Playwright) | 2 | real |
| 4. Fix loop (agentic Gemini) | 3 | real |
| 5. Render GIF / MP4 | 4 | real |
| 6. USDC settlement (Circle) | 5 | real |

## Layout

```
backend/
  main.py             # FastAPI app
  pipeline.py         # Orchestrator + in-memory job store
  config.py           # env loader (Gemini + browser + render + settlement)
  models.py           # Pydantic models (Diagnosis, Job, JobResult, ...)
  agents/
    diagnose.py       # Gemini Flash -> structured Diagnosis
    fix.py            # Agentic fix loop — drives the browser via Gemini
  scenarios/
    registry.py       # The 5 canonical scenarios + setup_steps
  browser/
    session.py        # BrowserSession — Playwright lifecycle manager
    actions.py        # Step executor (click, fill, type, ...)
  render/
    gif.py            # Stitch fix-step PNGs -> animated GIF + optional MP4
  chain/
    settlement.py     # USDC transfer via Circle Programmable Wallets
  auth/               # storage_state JSON per scenario (gitignored)
frontend/
  index.html          # Upload + progress + GIF viewer widget
tests/
  test_browser_harness.py  # Day 2 smoke tests
  test_fix_agent.py        # Day 3 fix loop tests (mocked Gemini)
  test_render.py           # Day 4 GIF render tests
  test_settlement.py       # Day 5 settlement tests (mocked Circle)
```

## Environment

See `.env.example`. Key variables:

- `GEMINI_API_KEY` — required for diagnosis and fix agents
- `BROWSER_HEADLESS`, `BROWSER_SLOW_MO` — browser control
- `GIF_FRAME_DURATION_MS`, `GIF_LAST_FRAME_HOLD_MS`, `GIF_MAX_WIDTH` — GIF tuning
- `RENDER_MP4` — set to `false` to skip MP4 (requires ffmpeg on PATH)
- `SETTLE_ENABLED` — set to `true` + provide Circle credentials to enable USDC settlement
