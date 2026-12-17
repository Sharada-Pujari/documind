"""Aggregates all route modules under the ``/api`` prefix."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    admin_dashboard,
    admin_documents,
    admin_employees,
    auth,
    chat,
    compare,
    conversations,
    employee,
    evaluation,
    health,
    search,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
# Administrator area (every route requires the admin role).
api_router.include_router(admin_dashboard.router)
api_router.include_router(admin_documents.router)
api_router.include_router(admin_employees.router)
# Employee area (every route requires the employee role).
api_router.include_router(employee.router)
# Shared RAG endpoints: any signed-in user, always limited to the documents that user may read.
api_router.include_router(search.router)
api_router.include_router(chat.router)
api_router.include_router(conversations.router)
api_router.include_router(compare.router)
# Pipeline quality evaluation: admin only.
api_router.include_router(evaluation.router)
