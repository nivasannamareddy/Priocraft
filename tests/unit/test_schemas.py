from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.models.enums import JobType
from backend.app.models.schemas import JobSubmitRequest


def test_job_submit_request_requires_strict_duration_float() -> None:
    with pytest.raises(ValidationError):
        JobSubmitRequest(
            job_type=JobType.ETL,
            payload={"ok": True},
            priority_hint=3,
            estimated_duration=1,
        )


def test_job_submit_request_accepts_valid_payload() -> None:
    request = JobSubmitRequest(
        job_type=JobType.SYNC,
        payload={"tenant": "acme"},
        priority_hint=5,
        estimated_duration=1.5,
    )

    assert request.job_type == JobType.SYNC
