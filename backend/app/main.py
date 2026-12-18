"""FastAPI application factory."""

from __future__ import annotations

import logging

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.security_headers import SecurityHeadersMiddleware
from app.core.spa import mount_spa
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

    production = settings.app_env == "production"
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="RAG-based document research assistant with grounded, cited answers.",
        lifespan=lifespan,
        # The interactive docs and the schema are a map of the API: useful in development, a gift to an attacker
        # in production.
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Added last = outermost, so even CORS pre-flight and error responses carry the security headers.
    app.add_middleware(
        SecurityHeadersMiddleware, production=production, trust_proxy_headers=settings.trust_proxy_headers
    )
    app.include_router(api_router)
    # Registered after the API router so it can only ever catch what the API did not claim.
    if settings.static_dir is not None and not mount_spa(app, settings.static_dir):
        logger.warning("STATIC_DIR is set but contains no index.html; the UI will not be served")

    # Log configuration facts only; never secrets.
    logger.info("Started %s v%s in %s mode", settings.app_name, settings.app_version, settings.app_env)
    return app


app = create_app()
