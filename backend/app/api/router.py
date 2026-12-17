"""Aggregates all route modules under the ``/api`` prefix."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import auth, chat, compare, conversations, documents, evaluation, health, search

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(documents.router)
api_router.include_router(search.router)
api_router.include_router(chat.router)
api_router.include_router(conversations.router)
api_router.include_router(compare.router)
api_router.include_router(evaluation.router)
