from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, cast

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from backend.app.core.settings import Settings, get_settings

bearer = HTTPBearer(auto_error=True)


@dataclass(frozen=True)
class CurrentUser:
    subject: str
    issuer: str | None = None
    email: str | None = None


@lru_cache(maxsize=8)
def fetch_jwks(jwks_url: str) -> dict[str, Any]:
    response = httpx.get(jwks_url, timeout=5)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("keys"), list):
        raise ValueError("OIDC JWKS endpoint returned an invalid payload")
    return payload


def jwks_url_for(settings: Settings) -> str:
    if settings.oidc_jwks_url:
        return settings.oidc_jwks_url
    if not settings.oidc_issuer_url:
        raise ValueError("OIDC issuer URL is not configured")
    return f"{settings.oidc_issuer_url.rstrip('/')}/.well-known/jwks.json"


def decode_oidc_token(token: str, settings: Settings) -> dict[str, Any]:
    if not settings.oidc_issuer_url or not settings.oidc_audience:
        raise ValueError("OIDC issuer and audience must be configured")
    try:
        header = jwt.get_unverified_header(token)
    except JWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token") from exc

    kid = header.get("kid")
    jwks = fetch_jwks(jwks_url_for(settings))
    key = next((item for item in jwks["keys"] if item.get("kid") == kid), None)
    if key is None:
        fetch_jwks.cache_clear()
        jwks = fetch_jwks(jwks_url_for(settings))
        key = next((item for item in jwks["keys"] if item.get("kid") == kid), None)
    if key is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown token signing key")

    try:
        return cast(
            dict[str, Any],
            jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=settings.oidc_audience,
                issuer=settings.oidc_issuer_url.rstrip("/"),
            ),
        )
    except JWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token") from exc


def decode_dev_token(token: str, settings: Settings) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            jwt.decode(
                token,
                settings.jwt_secret,
                algorithms=[settings.jwt_algorithm],
            ),
        )
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
        ) from exc


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
    settings: Settings = Depends(get_settings),
) -> CurrentUser:
    if settings.oidc_enabled:
        payload = decode_oidc_token(credentials.credentials, settings)
    else:
        if settings.environment.lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="OIDC auth is required in production",
            )
        payload = decode_dev_token(credentials.credentials, settings)

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing token subject",
        )
    email = payload.get("email")
    issuer = payload.get("iss")
    return CurrentUser(
        subject=subject,
        issuer=issuer if isinstance(issuer, str) else None,
        email=email if isinstance(email, str) else None,
    )


def validate_auth_configuration(settings: Settings) -> None:
    if settings.environment.lower() != "production":
        return
    if not settings.oidc_enabled:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OIDC_ISSUER_URL and OIDC_AUDIENCE are required in production",
        )
