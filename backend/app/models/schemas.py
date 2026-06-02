from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
)

from backend.app.models.enums import JobStatus, JobType


class JobSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_type: JobType = Field(..., description="Queue family for the submitted job.")
    payload: dict[str, Any] = Field(..., description="Arbitrary JSON payload, capped by middleware.")
    priority_hint: StrictInt = Field(..., ge=1, le=5)
    estimated_duration: StrictFloat = Field(..., gt=0, description="Estimated duration in minutes.")

    @field_validator("estimated_duration", mode="before")
    @classmethod
    def require_float_literal(cls, value: object) -> object:
        if not isinstance(value, float):
            raise ValueError("estimated_duration must be a JSON float")
        return value


class JobResponse(BaseModel):
    job_id: UUID
    job_type: JobType
    payload: dict[str, Any]
    priority_hint: int
    estimated_duration: float
    ml_score: float
    ml_score_confidence: float
    ml_model_version: str
    status: JobStatus
    is_cancelled: StrictBool = False
    cancelled_at: datetime | None = None
    worker_id: str | None = None
    attempt_count: int = 0
    error_message: str | None = None
    submitted_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class JobListResponse(BaseModel):
    items: list[JobResponse]
    total: int
    page: int
    page_size: int


class MetricsResponse(BaseModel):
    queue_depth_by_job_type: dict[JobType, int]
    worker_count: int
    throughput_per_minute: float
    average_latency_seconds: float
    failure_rate: float


class HealthResponse(BaseModel):
    service: str
    redis: str
    postgresql: str


class ErrorResponse(BaseModel):
    error: str
    message: str
    request_id: str
