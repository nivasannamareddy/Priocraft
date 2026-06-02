from __future__ import annotations

import asyncio
import os
import random
import signal
import socket
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from multiprocessing import Process
from uuid import UUID

import structlog
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.core.logging import configure_logging
from backend.app.core.settings import get_settings
from backend.app.db.models import JobRecord, WorkerRecord
from backend.app.db.session import create_engine, create_session_factory
from backend.app.models.enums import JobStatus, JobType
from backend.app.services.redis_queue import RedisQueue

logger = structlog.get_logger()


@dataclass
class WorkerRuntime:
    worker_id: str
    job_type: JobType
    stop_requested: bool = False


def parse_worker_counts(raw: str) -> dict[JobType, int]:
    counts: dict[JobType, int] = {job_type: 1 for job_type in JobType}
    for chunk in raw.split(","):
        if not chunk.strip():
            continue
        name, value = chunk.split("=", 1)
        counts[JobType(name.strip())] = int(value)
    return counts


SessionFactory = async_sessionmaker[AsyncSession]


async def register_worker(runtime: WorkerRuntime, session_factory: SessionFactory) -> None:
    hostname = socket.gethostname()
    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        statement = insert(WorkerRecord).values(
            worker_id=runtime.worker_id,
            job_type=runtime.job_type.value,
            hostname=hostname,
            pid=os.getpid(),
            started_at=now,
            last_heartbeat=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[WorkerRecord.worker_id],
            set_={
                "started_at": now,
                "stopped_at": None,
                "last_heartbeat": now,
                "pid": os.getpid(),
            },
        )
        await session.execute(statement)
        await session.commit()


async def heartbeat(runtime: WorkerRuntime, redis: RedisQueue, session_factory: SessionFactory) -> None:
    while not runtime.stop_requested:
        now = datetime.now(timezone.utc)
        await redis.client.setex(f"worker:{runtime.worker_id}:heartbeat", 15, now.isoformat())
        async with session_factory() as session:
            await session.execute(
                update(WorkerRecord).where(WorkerRecord.worker_id == runtime.worker_id).values(last_heartbeat=now)
            )
            await session.commit()
        await asyncio.sleep(5)


async def mark_running(
    job_id: str,
    runtime: WorkerRuntime,
    redis: RedisQueue,
    session_factory: SessionFactory,
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    await redis.update_job(
        job_id,
        status=JobStatus.RUNNING.value,
        worker_id=runtime.worker_id,
        started_at=now.isoformat(),
    )
    async with session_factory() as session:
        await session.execute(
            update(JobRecord)
            .where(JobRecord.job_id == UUID(job_id))
            .values(status=JobStatus.RUNNING.value, worker_id=runtime.worker_id, started_at=now)
        )
        await session.commit()
    job = await redis.get_job(job_id)
    if job is None:
        raise RuntimeError(f"claimed job {job_id} had no Redis metadata")
    return job


async def finish_job(
    job_id: str,
    status: JobStatus,
    redis: RedisQueue,
    session_factory: SessionFactory,
    error_message: str | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    await redis.complete_with_ttl(job_id, status)
    if error_message:
        await redis.update_job(job_id, error_message=error_message)
    async with session_factory() as session:
        await session.execute(
            update(JobRecord)
            .where(JobRecord.job_id == UUID(job_id))
            .values(status=status.value, completed_at=now, error_message=error_message)
        )
        await session.commit()


async def fail_or_requeue(
    job_id: str,
    runtime: WorkerRuntime,
    redis: RedisQueue,
    session_factory: SessionFactory,
    exc: BaseException,
) -> None:
    job = await redis.get_job(job_id)
    if job is None:
        return
    attempt_count = int(job.get("attempt_count", 0)) + 1
    await redis.update_job(job_id, attempt_count=attempt_count, error_message=str(exc))
    if attempt_count < 3:
        delay = 2**attempt_count
        logger.warning(
            "job_requeue_scheduled",
            job_id=job_id,
            attempt_count=attempt_count,
            delay=delay,
        )
        await asyncio.sleep(delay)
        score = float(job["ml_score"]) + (datetime.now(timezone.utc).timestamp() / 1e13)
        await redis.update_job(job_id, status=JobStatus.PENDING.value)
        await redis.client.zadd(redis.queue_key(runtime.job_type), {job_id: score})
        async with session_factory() as session:
            await session.execute(
                update(JobRecord)
                .where(JobRecord.job_id == UUID(job_id))
                .values(status=JobStatus.PENDING.value, attempt_count=attempt_count, error_message=str(exc))
            )
            await session.commit()
        return
    score = float(job["ml_score"]) + (datetime.now(timezone.utc).timestamp() / 1e13)
    await redis.move_to_dlq(runtime.job_type, job_id, score)
    await finish_job(job_id, JobStatus.DEAD, redis, session_factory, str(exc))


async def execute_job(
    job_id: str,
    runtime: WorkerRuntime,
    redis: RedisQueue,
    session_factory: SessionFactory,
) -> None:
    job = await mark_running(job_id, runtime, redis, session_factory)
    duration_minutes = float(str(job["estimated_duration"]))
    jitter = random.uniform(0.8, 1.2)
    execution_seconds = duration_minutes * 60 * jitter
    timeout_seconds = duration_minutes * 60 * 2.5
    try:
        if random.random() < 0.10:
            raise RuntimeError("injected failure for retry validation")
        await asyncio.wait_for(asyncio.sleep(execution_seconds), timeout=timeout_seconds)
    except TimeoutError as exc:
        logger.error("job_timeout", job_id=job_id, worker_id=runtime.worker_id)
        await fail_or_requeue(job_id, runtime, redis, session_factory, exc)
    except BaseException as exc:
        logger.error("job_failed", job_id=job_id, traceback=traceback.format_exc())
        await fail_or_requeue(job_id, runtime, redis, session_factory, exc)
    else:
        await finish_job(job_id, JobStatus.COMPLETED, redis, session_factory)
        async with session_factory() as session:
            await session.execute(
                update(WorkerRecord)
                .where(WorkerRecord.worker_id == runtime.worker_id)
                .values(jobs_completed=WorkerRecord.jobs_completed + 1)
            )
            await session.commit()


async def poll(runtime: WorkerRuntime) -> None:
    settings = get_settings()
    redis = RedisQueue.from_settings(settings)
    await redis.start()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    await register_worker(runtime, session_factory)
    heartbeat_task = asyncio.create_task(heartbeat(runtime, redis, session_factory))
    try:
        while not runtime.stop_requested:
            try:
                job_id = await redis.claim_job(runtime.job_type)
                if job_id:
                    await execute_job(job_id, runtime, redis, session_factory)
                    await asyncio.sleep(0.1)
                else:
                    await asyncio.sleep(1.0)
            except BaseException:
                logger.error("worker_outer_loop_failure", traceback=traceback.format_exc())
                await asyncio.sleep(1.0)
    finally:
        runtime.stop_requested = True
        heartbeat_task.cancel()
        now = datetime.now(timezone.utc)
        async with session_factory() as session:
            await session.execute(
                update(WorkerRecord).where(WorkerRecord.worker_id == runtime.worker_id).values(stopped_at=now)
            )
            await session.commit()
        await redis.close()
        await engine.dispose()


def run_worker(job_type: JobType) -> None:
    configure_logging()
    hostname = socket.gethostname()
    runtime = WorkerRuntime(f"{job_type.value}-{hostname}-{os.getpid()}", job_type)

    def request_stop(signum: int, frame: object) -> None:
        logger.info("worker_stop_requested", signum=signum)
        runtime.stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    asyncio.run(poll(runtime))


def main() -> None:
    settings = get_settings()
    processes: list[Process] = []
    for job_type, count in parse_worker_counts(settings.job_type_worker_count).items():
        for _ in range(count):
            process = Process(target=run_worker, args=(job_type,), daemon=False)
            process.start()
            processes.append(process)
    for process in processes:
        process.join()


if __name__ == "__main__":
    main()
