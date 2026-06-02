from __future__ import annotations

from enum import StrEnum


class JobType(StrEnum):
    ETL = "ETL"
    REPORT = "REPORT"
    NOTIFICATION = "NOTIFICATION"
    SYNC = "SYNC"
    CLEANUP = "CLEANUP"


class JobStatus(StrEnum):
    PENDING = "PENDING"
    CLAIMED = "CLAIMED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DEAD = "DEAD"
