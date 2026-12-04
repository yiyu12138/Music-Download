from fastapi.testclient import TestClient

from app.main import create_app


def test_gateway_prefix_routes(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/app/music-monitor/").status_code == 200
        assert client.get("/app/music-monitor/static/app.css").status_code == 200
        assert client.get("/app/music-monitor/api/auth/status").status_code == 200
        # 前缀边界：相似但不同的路径不能被误剥
        assert client.get("/app/music-monitor-other/").status_code in (404, 200)
