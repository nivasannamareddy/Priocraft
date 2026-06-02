from __future__ import annotations

from backend.app.models.enums import JobType
from worker.runner import parse_worker_counts


def test_parse_worker_counts_overrides_configured_job_types() -> None:
    counts = parse_worker_counts("ETL=4,REPORT=2")

    assert counts[JobType.ETL] == 4
    assert counts[JobType.REPORT] == 2
    assert counts[JobType.CLEANUP] == 1
