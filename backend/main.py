"""FastAPI entry point for Fix GIF."""

from __future__ import annotations

import logging
from uuid import uuid4

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import STORAGE_DIR, job_dir

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
from backend.pipeline import create_job, get_status, run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
)

app = FastAPI(title="Fix GIF", version="0.1.0")

# Wide-open CORS for local widget development. Tighten before deploy.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve job artifacts (Day 4 will write GIFs/MP4s here).
app.mount("/static", StaticFiles(directory=str(STORAGE_DIR)), name="static")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


@app.post("/api/fix")
async def create_fix(
    background: BackgroundTasks,
    screenshot: UploadFile = File(...),
    problem: str = Form(...),
    app_hint: str = Form(""),
) -> dict:
    if not screenshot.content_type or not screenshot.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="screenshot must be an image")

    job_id = str(uuid4())
    target = job_dir(job_id) / "screenshot.png"
    target.write_bytes(await screenshot.read())

    create_job(job_id)
    background.add_task(run_pipeline, job_id, str(target), problem, app_hint)

    return {"job_id": job_id}


@app.get("/api/fix/{job_id}")
async def fix_status(job_id: str) -> JSONResponse:
    status = get_status(job_id)
    if status.get("status") == "unknown":
        raise HTTPException(status_code=404, detail="job not found")
    return JSONResponse(status)


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")
