from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, cast
from uuid import UUID, uuid4

import structlog
import structlog.contextvars
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.app.core.logging import configure_logging
from backend.app.core.security import CurrentUser, get_current_user, validate_auth_configuration
from backend.app.core.settings import get_settings
from backend.app.db.session import create_engine, create_session_factory
from backend.app.models.enums import JobStatus, JobType
from backend.app.models.schemas import (
    ErrorResponse,
    HealthResponse,
    JobListResponse,
    JobResponse,
    JobSubmitRequest,
)
from backend.app.services.jobs import JobService
from backend.app.services.metrics import collect_metrics
from backend.app.services.ml import MLScorer
from backend.app.services.redis_queue import RedisQueue

configure_logging()
logger = structlog.get_logger()
limiter = Limiter(key_func=get_remote_address)


class BodySizeMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, max_bytes: int) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > self.max_bytes:
            return Response(
                json.dumps({"error": "request_too_large", "message": "Request body exceeds 64KB", "request_id": ""}),
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                media_type="application/json",
            )
        return await call_next(request)


class TimeoutMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: FastAPI, timeout_seconds: float) -> None:
        super().__init__(app)
        self.timeout_seconds = timeout_seconds

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        try:
            return await asyncio.wait_for(call_next(request), timeout=self.timeout_seconds)
        except TimeoutError:
            return Response(
                json.dumps({"error": "timeout", "message": "Request exceeded 30 seconds", "request_id": ""}),
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                media_type="application/json",
            )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("x-content-type-options", "nosniff")
        response.headers.setdefault("x-frame-options", "DENY")
        response.headers.setdefault("referrer-policy", "no-referrer")
        response.headers.setdefault("permissions-policy", "geolocation=(), microphone=(), camera=()")
        if request.url.scheme == "https":
            response.headers.setdefault(
                "strict-transport-security",
                "max-age=31536000; includeSubDomains",
            )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    validate_auth_configuration(settings)
    redis = RedisQueue.from_settings(settings)
    await redis.start()
    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    async with engine.begin() as conn:
        await conn.execute(text("SELECT 1"))
    ml = MLScorer(settings)
    ml.load()
    ml.warm()
    app.state.redis = redis
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.ml = ml
    logger.info("startup_complete")
    try:
        yield
    finally:
        await redis.close()
        await engine.dispose()
        logger.info("shutdown_complete")


app = FastAPI(
    title="Priocraft API",
    version="0.1.0",
    lifespan=lifespan,
    responses={429: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
)
app.state.limiter = limiter

settings = get_settings()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(BodySizeMiddleware, max_bytes=settings.max_request_bytes)  # type: ignore[arg-type]
app.add_middleware(TimeoutMiddleware, timeout_seconds=settings.request_timeout_seconds)  # type: ignore[arg-type]
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_as_strings,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Idempotency-Key", "Content-Type"],
)


@app.middleware("http")
async def bind_request_id(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    request_id = request.headers.get("x-request-id", str(uuid4()))
    structlog.contextvars.bind_contextvars(request_id=request_id)
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    structlog.contextvars.clear_contextvars()
    return response


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> Response:
    request_id = request.headers.get("x-request-id", "")
    return Response(
        ErrorResponse(error="rate_limited", message=str(exc.detail), request_id=request_id).model_dump_json(),
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        media_type="application/json",
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> Response:
    request_id = request.headers.get("x-request-id", "")
    logger.exception("unhandled_exception", exc_info=exc)
    return Response(
        ErrorResponse(error="internal_error", message="Internal server error", request_id=request_id).model_dump_json(),
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        media_type="application/json",
    )


async def get_session(request: Request) -> AsyncGenerator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_redis(request: Request) -> RedisQueue:
    return cast(RedisQueue, request.app.state.redis)


def get_ml(request: Request) -> MLScorer:
    return cast(MLScorer, request.app.state.ml)


def service(
    session: AsyncSession = Depends(get_session),
    redis: RedisQueue = Depends(get_redis),
    ml: MLScorer = Depends(get_ml),
) -> JobService:
    return JobService(redis, ml, session)


@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
async def health(request: Request) -> HealthResponse:
    redis: RedisQueue = request.app.state.redis
    async_session_factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    await redis.client.ping()
    async with async_session_factory() as session:
        await session.execute(text("SELECT 1"))
    return HealthResponse(service="ok", redis="ok", postgresql="ok")


@app.post("/api/v1/jobs", response_model=JobResponse, status_code=201, tags=["jobs"])
@limiter.limit("60/minute")
async def submit_job(
    request: Request,
    body: JobSubmitRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: CurrentUser = Depends(get_current_user),
    jobs: JobService = Depends(service),
) -> JobResponse:
    logger.info("submit_job", user=current_user.subject, job_type=body.job_type.value)
    return await jobs.submit(body, idempotency_key)


@app.get("/api/v1/jobs", response_model=JobListResponse, tags=["jobs"])
async def list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    status_filter: JobStatus | None = Query(None, alias="status"),
    job_type: JobType | None = None,
    current_user: CurrentUser = Depends(get_current_user),
    jobs: JobService = Depends(service),
) -> JobListResponse:
    return await jobs.list(page, page_size, status_filter, job_type)


@app.get("/api/v1/jobs/{job_id}", response_model=JobResponse, tags=["jobs"])
async def get_job(
    job_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    jobs: JobService = Depends(service),
) -> JobResponse:
    job = await jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.delete("/api/v1/jobs/{job_id}", response_model=JobResponse, tags=["jobs"])
async def cancel_job(
    job_id: UUID,
    current_user: CurrentUser = Depends(get_current_user),
    jobs: JobService = Depends(service),
) -> JobResponse:
    job = await jobs.cancel(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/v1/metrics", tags=["metrics"])
async def metrics(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Any:
    redis: RedisQueue = request.app.state.redis
    return await collect_metrics(redis, session)


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
