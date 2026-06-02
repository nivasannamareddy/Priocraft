from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import Select, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models import JobRecord
from backend.app.models.enums import JobStatus, JobType
from backend.app.models.schemas import JobListResponse, JobResponse, JobSubmitRequest
from backend.app.services.ml import MLScorer
from backend.app.services.redis_queue import RedisQueue


class JobService:
    def __init__(self, redis: RedisQueue, ml: MLScorer, session: AsyncSession) -> None:
        self.redis = redis
        self.ml = ml
        self.session = session

    async def submit(self, request: JobSubmitRequest, idempotency_key: str | None) -> JobResponse:
        if idempotency_key:
            cached = await self.redis.get_idempotent_response(idempotency_key)
            if cached:
                return JobResponse.model_validate_json(cached)

        job_id = uuid4()
        submitted_at = datetime.now(timezone.utc)
        queue_depth = int(await self.redis.client.zcard(self.redis.queue_key(request.job_type)))
        score_result = self.ml.score(
            request.job_type,
            request.estimated_duration,
            request.priority_hint,
            submitted_at,
            queue_depth,
        )
        queue_score = score_result.score + (submitted_at.timestamp() / 1e13)
        response = JobResponse(
            job_id=job_id,
            job_type=request.job_type,
            payload=request.payload,
            priority_hint=request.priority_hint,
            estimated_duration=request.estimated_duration,
            ml_score=score_result.score,
            ml_score_confidence=score_result.confidence,
            ml_model_version=score_result.model_version,
            status=JobStatus.PENDING,
            is_cancelled=False,
            submitted_at=submitted_at,
        )
        await self.redis.put_job(
            request.job_type,
            str(job_id),
            queue_score,
            json.loads(response.model_dump_json()),
        )
        self.session.add(
            JobRecord(
                **response.model_dump(exclude={"job_type", "status"}),
                job_type=response.job_type.value,
                status=response.status.value,
            )
        )
        await self.session.commit()
        if idempotency_key:
            await self.redis.cache_idempotent_response(idempotency_key, response.model_dump_json())
        return response

    async def get(self, job_id: UUID) -> JobResponse | None:
        redis_job = await self.redis.get_job(str(job_id))
        if redis_job:
            return JobResponse.model_validate(redis_job)
        record = await self.session.get(JobRecord, job_id)
        return self._from_record(record) if record else None

    async def list(
        self,
        page: int,
        page_size: int,
        status: JobStatus | None,
        job_type: JobType | None,
    ) -> JobListResponse:
        query: Select[tuple[JobRecord]] = select(JobRecord)
        count_query = select(func.count()).select_from(JobRecord)
        if status:
            query = query.where(JobRecord.status == status.value)
            count_query = count_query.where(JobRecord.status == status.value)
        if job_type:
            query = query.where(JobRecord.job_type == job_type.value)
            count_query = count_query.where(JobRecord.job_type == job_type.value)
        result = await self.session.execute(
            query.order_by(JobRecord.submitted_at.desc()).offset((page - 1) * page_size).limit(page_size)
        )
        total = int(await self.session.scalar(count_query) or 0)
        return JobListResponse(
            items=[self._from_record(item) for item in result.scalars()],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def cancel(self, job_id: UUID) -> JobResponse | None:
        now = datetime.now(timezone.utc)
        await self.redis.update_job(str(job_id), is_cancelled=True, cancelled_at=now.isoformat())
        await self.session.execute(
            update(JobRecord).where(JobRecord.job_id == job_id).values(is_cancelled=True, cancelled_at=now)
        )
        await self.session.commit()
        return await self.get(job_id)

    @staticmethod
    def _from_record(record: JobRecord) -> JobResponse:
        data = {column.name: getattr(record, column.name) for column in JobRecord.__table__.columns}
        return JobResponse.model_validate(data)
