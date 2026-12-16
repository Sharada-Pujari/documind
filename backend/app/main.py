"""FastAPI application factory."""

from __future__ import annotations

import logging

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.warmup import start_warmup

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Runs only when the server really starts (TestClient used without `with` skips it), so unit
    # tests never load the real models.
    start_warmup(get_settings())
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="RAG-based document research assistant with grounded, cited answers.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    # Log configuration facts only; never secrets.
    logger.info("Started %s v%s in %s mode", settings.app_name, settings.app_version, settings.app_env)
    return app


app = create_app()
