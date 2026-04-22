"""Pydantic models shared across the pipeline."""

from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ---------- Diagnosis ----------

Software = Literal["google_sheets", "notion", "gmail", "slack", "unknown"]
ProblemType = Literal[
    "formula_error",
    "ui_misconfiguration",
    "missing_setting",
    "permission_issue",
    "other",
]
CanonicalScenario = Literal[
    "sheets_vlookup",
    "sheets_format",
    "notion_share",
    "gmail_filter",
    "slack_notify",
    "unsupported",
]


class Diagnosis(BaseModel):
    software: Software
    problem_type: ProblemType
    root_cause: str = Field(..., description="One-sentence explanation of what's wrong.")
    canonical_scenario: CanonicalScenario
    fix_intent: str = Field(..., description="What a successful fix would accomplish.")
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
