"""Liveness and readiness probes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.core.config import Settings, get_settings
from app.database.postgres import check_postgres
from app.database.qdrant import check_qdrant
from app.schemas.health import DependencyStatus, HealthResponse, ReadinessResponse

router = APIRouter(prefix="/health", tags=["health"])


@router.get("", response_model=HealthResponse)
def liveness(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Process is up. Does not touch external services."""
    return HealthResponse(status="ok", app=settings.app_name, version=settings.app_version)


@router.get("/ready", response_model=ReadinessResponse)
def readiness(response: Response) -> ReadinessResponse:
    """Verifies PostgreSQL and Qdrant are reachable; 503 if either is down."""
    pg_ok, pg_err = check_postgres()
    qd_ok, qd_err = check_qdrant()
    all_ok = pg_ok and qd_ok
    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        postgres=DependencyStatus(ok=pg_ok, error=pg_err),
        qdrant=DependencyStatus(ok=qd_ok, error=qd_err),
    )
