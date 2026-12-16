"""Aggregates all route modules under the ``/api`` prefix."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import auth, documents, health

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(documents.router)
# Later phases register: chat, evaluation.
