import re
from pathlib import Path

from fastapi.testclient import TestClient

from opatek.main import FRONTEND_DIST, create_app


def test_health_identifies_application_without_a_build(tmp_path: Path):
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "application": "Opa TEK"}
        assert client.get("/").status_code == 503


def test_built_shell_and_every_referenced_asset_are_served():
    assert (FRONTEND_DIST / "index.html").is_file(), "Build frontend before running tests"
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        response = client.get("/")
        assert response.status_code == 200
        assert '<title>Opa TEK</title>' in response.text
        assert 'id="root"' in response.text
        paths = re.findall(r'(?:src|href)="(/assets/[^"]+)"', response.text)
        assert any(path.endswith('.js') for path in paths)
        assert any(path.endswith('.css') for path in paths)
        for path in paths:
            asset = client.get(path)
            assert asset.status_code == 200
            assert asset.content == (FRONTEND_DIST / path.lstrip('/')).read_bytes()
        assert client.get('/api/v1/unknown').status_code == 404
        assert client.get('/assets/missing.js').status_code == 404
        assert client.get('/assets/%2e%2e/%2e%2e/AGENTS.md').status_code == 404


def test_untrusted_host_is_rejected():
    with TestClient(create_app(), base_url="http://untrusted.example") as client:
        assert client.get('/api/v1/health').status_code == 400
