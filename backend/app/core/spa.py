"""Serve the built React app from the API process (single-container deployments).

With docker-compose, nginx serves the frontend and proxies ``/api``. Free hosting tiers run ONE container, so the
API can serve the compiled frontend itself. This is opt-in (``STATIC_DIR``) and changes nothing otherwise.

Rules:
* ``/api/*`` is never handled here: an unknown API path stays a JSON 404 instead of silently returning the page.
* A real file inside the directory is served as is (hashed assets are cached for a year).
* Any other path returns ``index.html`` so client-side routes survive a reload (never cached, it names the assets).
* The requested path is resolved and must stay inside the directory (no ``..`` or absolute-path tricks).
* Pages carry the same strict Content-Security-Policy as the nginx setup: our own scripts and styles only.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
PAGE_HEADERS = {"Content-Security-Policy": CSP, "Cache-Control": "no-cache"}
ASSET_HEADERS = {"Content-Security-Policy": CSP, "Cache-Control": "public, max-age=31536000, immutable"}


def mount_spa(app: FastAPI, directory: Path) -> bool:
    """Register the catch-all UI route. Returns False (and registers nothing) if the build is missing."""
    root = directory.resolve()
    index = root / "index.html"
    if not index.is_file():
        return False

    # include_in_schema=False: this is the UI, not part of the API description.
    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            is_asset = candidate.relative_to(root).parts[:1] == ("assets",)
            return FileResponse(candidate, headers=ASSET_HEADERS if is_asset else PAGE_HEADERS)
        return FileResponse(index, headers=PAGE_HEADERS)

    return True
