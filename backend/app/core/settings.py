from __future__ import annotations

from functools import lru_cache

from pydantic import AnyHttpUrl, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "Priocraft"
    environment: str = "local"
    database_url: str = "postgresql+asyncpg://queue:queue@localhost:5432/queue"
    redis_url: str = "redis://localhost:6379/0"
    redis_password: str | None = None
    jwt_secret: str = Field(default="dev-only-change-me", min_length=16)
    jwt_algorithm: str = "HS256"
    oidc_issuer_url: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    cors_allowed_origins: list[AnyHttpUrl] = []
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "0.0.0.0", "backend"]
    max_request_bytes: int = 64 * 1024
    request_timeout_seconds: float = 30.0
    ml_scoring_enabled: bool = True
    model_path: str = "ml/models/latest.joblib"
    job_type_worker_count: str = "ETL=2,REPORT=2,NOTIFICATION=2,SYNC=2,CLEANUP=1"

    @property
    def cors_origins_as_strings(self) -> list[str]:
        return [str(origin).rstrip("/") for origin in self.cors_allowed_origins]

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer_url and self.oidc_audience)


@lru_cache
def get_settings() -> Settings:
    return Settings()
