"""Pydantic models shared across the pipeline."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


# ---------- Diagnosis ----------


class Diagnosis(BaseModel):
    detected_app: str = Field(
        ...,
        description="Name of the application or website shown in the screenshot (e.g. 'Google Sheets', 'Notion', 'Slack', 'Google Gemini').",
    )
    detected_url: Optional[str] = Field(
        None,
        description="URL of the app if recognisable from the screenshot or provided by the user.",
    )
    problem_type: str = Field(
        ...,
        description="Short category like 'formula_error', 'ui_bug', 'permission_issue', etc.",
    )
    root_cause: str = Field(..., description="One-sentence explanation of what's wrong.")
    fix_intent: str = Field(..., description="What a successful fix would accomplish.")
    fix_steps: str = Field(
        ...,
        description="Concise step-by-step description of how to fix this in the UI.",
    )
    confidence: float = Field(..., ge=0.0, le=1.0)


# ---------- Job state ----------

class JobStatus(str, Enum):
    QUEUED = "queued"
    DIAGNOSING = "diagnosing"
    ROUTING = "routing"
    SETUP = "setup"
    FIXING = "fixing"
    RENDERING = "rendering"
    SETTLING = "settling"
    DONE = "done"
    ERROR = "error"


class JobProgress(BaseModel):
    stage: JobStatus = JobStatus.QUEUED
    percent: int = 0
    txns: int = 0  # Day 5: real on-chain tx count
    message: str = ""


class JobResult(BaseModel):
    gif_url: Optional[str] = None
    mp4_url: Optional[str] = None
    duration_sec: Optional[float] = None
    cost_usdc: Optional[float] = None
    tx_hash: Optional[str] = None
    blockchain: Optional[str] = None
    diagnosis: Optional[Diagnosis] = None


class Job(BaseModel):
    job_id: str
    status: JobStatus = JobStatus.QUEUED
    progress: JobProgress = Field(default_factory=JobProgress)
    result: JobResult = Field(default_factory=JobResult)
    error: Optional[str] = None
