from __future__ import annotations

from backend.app.main import app


def test_openapi_contains_versioned_job_routes() -> None:
    routes = {route.path for route in app.routes}

    assert "/api/v1/jobs" in routes
    assert "/api/v1/jobs/{job_id}" in routes
    assert "/api/v1/health" in routes
