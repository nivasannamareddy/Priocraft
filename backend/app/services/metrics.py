from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models import JobRecord, WorkerRecord
from backend.app.models.enums import JobStatus
from backend.app.models.schemas import MetricsResponse
from backend.app.services.redis_queue import RedisQueue


async def collect_metrics(redis: RedisQueue, session: AsyncSession) -> MetricsResponse:
    depths = await redis.depths()
    worker_count = int(await session.scalar(select(func.count()).select_from(WorkerRecord)) or 0)
    completed = int(
        await session.scalar(
            select(func.count()).select_from(JobRecord).where(JobRecord.status == JobStatus.COMPLETED.value)
        )
        or 0
    )
    failed = int(
        await session.scalar(
            select(func.count()).select_from(JobRecord).where(JobRecord.status == JobStatus.FAILED.value)
        )
        or 0
    )
    latency = float(
        await session.scalar(
            select(func.avg(func.extract("epoch", JobRecord.completed_at - JobRecord.started_at))).where(
                JobRecord.completed_at.is_not(None), JobRecord.started_at.is_not(None)
            )
        )
        or 0.0
    )
    return MetricsResponse(
        queue_depth_by_job_type=depths,
        worker_count=worker_count,
        throughput_per_minute=float(completed),
        average_latency_seconds=latency,
        failure_rate=failed / max(completed + failed, 1),
    )
