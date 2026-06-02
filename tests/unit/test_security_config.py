from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.app.core.security import validate_auth_configuration
from backend.app.core.settings import Settings


def test_production_requires_oidc_configuration() -> None:
    settings = Settings(environment="production", jwt_secret="x" * 32)

    with pytest.raises(HTTPException):
        validate_auth_configuration(settings)


def test_production_accepts_oidc_configuration() -> None:
    settings = Settings(
        environment="production",
        jwt_secret="x" * 32,
        oidc_issuer_url="https://issuer.example.com",
        oidc_audience="https://api.example.com",
    )

    validate_auth_configuration(settings)
