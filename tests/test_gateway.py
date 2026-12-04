from fastapi.testclient import TestClient

from app.main import create_app


def test_legacy_prefix_routes(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/app/music-monitor/").status_code == 200
        css = client.get("/app/music-monitor/static/app.css")
        assert css.status_code == 200
        assert "text/css" in css.headers.get("content-type", "")
        assert client.get("/app/music-monitor/api/auth/status").status_code == 200
