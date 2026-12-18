"""The API can serve the built frontend (single-container hosting) without weakening anything else."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.spa import mount_spa


@pytest.fixture
def site(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (tmp_path / "assets" / "app-123.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    secret = tmp_path.parent / "outside-secret.txt"
    secret.write_text("do not serve", encoding="utf-8")
    return tmp_path


@pytest.fixture
def client(site: Path) -> TestClient:
    app = FastAPI()

    @app.get("/api/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    assert mount_spa(app, site) is True
    return TestClient(app)


def test_root_and_client_side_routes_return_the_page_uncached(client: TestClient) -> None:
    for path in ("/", "/admin/overview", "/employee/chat"):
        r = client.get(path)
        assert r.status_code == 200 and "app" in r.text
        assert r.headers["cache-control"] == "no-cache"
        assert "script-src 'self'" in r.headers["content-security-policy"]


def test_hashed_assets_are_cached_and_other_files_are_served(client: TestClient) -> None:
    asset = client.get("/assets/app-123.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert client.get("/favicon.svg").status_code == 200


def test_api_routes_win_and_unknown_api_paths_stay_404(client: TestClient) -> None:
    assert client.get("/api/ping").json() == {"ok": True}
    missing = client.get("/api/nope")
    assert missing.status_code == 404
    assert "app" not in missing.text  # JSON error, not the page


@pytest.mark.parametrize("path", ["/../outside-secret.txt", "/%2e%2e/outside-secret.txt", "/assets/../../outside-secret.txt"])
def test_cannot_escape_the_directory(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert "do not serve" not in r.text


def test_missing_build_registers_nothing(tmp_path: Path) -> None:
    app = FastAPI()
    assert mount_spa(app, tmp_path) is False
    assert TestClient(app).get("/").status_code == 404
