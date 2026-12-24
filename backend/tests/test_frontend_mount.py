"""The built web application is served at / without shadowing the API."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.errors import install_exception_handlers
from app.main import mount_frontend


def _app(dist: Path) -> FastAPI:
    app = FastAPI()
    install_exception_handlers(app)

    @app.get("/api/v1/ping")
    def ping() -> dict[str, str]:
        return {"ok": "yes"}

    mount_frontend(app, dist)
    return app


def test_spa_fallback_and_assets(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (tmp_path / "assets" / "main.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path.parent / "secret.txt").write_text("no", encoding="utf-8")
    client = TestClient(_app(tmp_path))
    assert client.get("/").text == "<html>app</html>"
    assert client.get("/routes/planner").text == "<html>app</html>"  # client-side route
    assert client.get("/assets/main.js").text == "console.log(1)"
    assert client.get("/api/v1/ping").json() == {"ok": "yes"}
    assert client.get("/api/v1/missing").status_code == 404  # API paths are never the SPA
    assert "no" != client.get("/../secret.txt").text  # no traversal outside the build


def test_missing_build_mounts_nothing(tmp_path: Path) -> None:
    app = FastAPI()
    assert mount_frontend(app, tmp_path / "absent") is False
    assert TestClient(app).get("/").status_code == 404


def test_frontend_csp_differs_from_api_csp() -> None:
    from app.middleware.request_context import FRONTEND_CSP, security_headers

    assert security_headers("/", False)["Content-Security-Policy"] == FRONTEND_CSP
    assert security_headers("/api/v1/traffic", False)["Content-Security-Policy"].startswith("default-src 'none'")
    assert "script-src 'self'" in FRONTEND_CSP and "unsafe-eval" not in FRONTEND_CSP
