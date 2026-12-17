"""Administrator: overview and analytics (all numbers come from the database and the activity log)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.database.postgres import get_db
from app.schemas.admin import AnalyticsOut, DashboardOut
from app.services import admin_service

router = APIRouter(prefix="/admin", tags=["admin: dashboard"], dependencies=[Depends(require_admin)])


@router.get("/dashboard", response_model=DashboardOut)
def dashboard(db: Session = Depends(get_db)) -> DashboardOut:
    return admin_service.dashboard(db)


@router.get("/analytics", response_model=AnalyticsOut)
def analytics(days: int = Query(14, ge=1, le=90), db: Session = Depends(get_db)) -> AnalyticsOut:
    return admin_service.analytics(db, days)
