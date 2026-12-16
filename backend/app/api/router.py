"""Aggregates all route modules under the ``/api`` prefix."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import health

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
# Later phases register: auth, documents, chat, evaluation.
