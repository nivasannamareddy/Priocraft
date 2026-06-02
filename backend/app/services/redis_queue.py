from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, cast

from redis.asyncio import ConnectionPool, Redis

from backend.app.core.settings import Settings
from backend.app.models.enums import JobStatus, JobType

CLAIM_LUA = """
local queue_key = KEYS[1]
local job_prefix = ARGV[1]
local ids = redis.call('ZRANGE', queue_key, 0, 0, 'REV')
if #ids == 0 then
  return nil
end
local job_id = ids[1]
local job_key = job_prefix .. job_id
local status = redis.call('HGET', job_key, 'status')
if status ~= 'PENDING' then
  redis.call('ZREM', queue_key, job_id)
  return nil
end
redis.call('HSET', job_key, 'status', 'CLAIMED')
redis.call('ZREM', queue_key, job_id)
return job_id
"""


class RedisQueue:
    def __init__(self, client: Redis) -> None:
        self.client = client
        self.claim_sha: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> RedisQueue:
        pool = ConnectionPool.from_url(
            settings.redis_url,
            password=settings.redis_password,
            max_connections=20,
            decode_responses=True,
        )
        return cls(Redis(connection_pool=pool))

    async def start(self) -> None:
        await self.client.ping()
        self.claim_sha = await self.client.script_load(CLAIM_LUA)

    async def close(self) -> None:
        await self.client.aclose()

    def queue_key(self, job_type: JobType | str) -> str:
        return f"queue:{job_type}"

    def job_key(self, job_id: str) -> str:
        return f"job:{job_id}"

    async def put_job(self, job_type: JobType, job_id: str, score: float, metadata: dict[str, Any]) -> None:
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.hset(self.job_key(job_id), mapping=cast(Any, self._encode_mapping(metadata)))
            pipe.zadd(self.queue_key(job_type), {job_id: score})
            await pipe.execute()

    async def claim_job(self, job_type: JobType) -> str | None:
        if not self.claim_sha:
            raise RuntimeError("claim script has not been loaded")
        result = await self.client.evalsha(self.claim_sha, 1, self.queue_key(job_type), "job:")
        return str(result) if result else None

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        data = await self.client.hgetall(self.job_key(job_id))
        if not data:
            return None
        return self._decode_mapping(cast(dict[str, str], data))

    async def update_job(self, job_id: str, **fields: Any) -> None:
        await self.client.hset(self.job_key(job_id), mapping=cast(Any, self._encode_mapping(fields)))

    async def complete_with_ttl(self, job_id: str, status: JobStatus) -> None:
        await self.update_job(
            job_id,
            status=status.value,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        await self.client.expire(self.job_key(job_id), 7 * 24 * 60 * 60)

    async def move_to_dlq(self, job_type: JobType, job_id: str, score: float) -> None:
        await self.client.zadd(f"dlq:{job_type}", {job_id: score})

    async def depths(self) -> dict[JobType, int]:
        return {job_type: int(await self.client.zcard(self.queue_key(job_type))) for job_type in JobType}

    async def cache_idempotent_response(self, key: str, payload: str) -> None:
        await self.client.setex(f"idempotency:{key}", 24 * 60 * 60, payload)

    async def get_idempotent_response(self, key: str) -> str | None:
        value = await self.client.get(f"idempotency:{key}")
        return str(value) if value else None

    @staticmethod
    def _encode_mapping(mapping: dict[str, Any]) -> dict[str, str | int | float]:
        encoded: dict[str, str | int | float] = {}
        for key, value in mapping.items():
            if value is None:
                continue
            if isinstance(value, bool):
                encoded[key] = "true" if value else "false"
            elif isinstance(value, int | float | str):
                encoded[key] = value
            else:
                encoded[key] = json.dumps(value, default=str)
        return encoded

    @staticmethod
    def _decode_mapping(mapping: dict[str, str]) -> dict[str, Any]:
        decoded: dict[str, Any] = {}
        for key, value in mapping.items():
            if value in {"true", "false"}:
                decoded[key] = value == "true"
                continue
            if key in {"payload"}:
                decoded[key] = json.loads(value)
                continue
            decoded[key] = value
        return decoded
