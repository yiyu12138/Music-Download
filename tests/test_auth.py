from fastapi.testclient import TestClient

from app.main import create_app


def test_first_run_setup_login_csrf(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        assert status["needs_setup"] is True
        assert status["authenticated"] is False

        assert client.get("/api/dashboard").status_code == 401

        resp = client.post("/api/auth/setup", json={"password": "supersecret"})
        assert resp.status_code == 200
        csrf = resp.json()["csrf_token"]
        assert client.get("/api/dashboard").status_code == 200

        # 缺少 CSRF 头的写请求必须拒绝
        assert client.post("/api/tasks/retry-failed").status_code == 403

        resp = client.post("/api/tasks/retry-failed", headers={"X-CSRF-Token": csrf})
        assert resp.status_code == 200

        assert client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert client.get("/api/dashboard").status_code == 401

        # 重复 setup 不允许
        assert client.post("/api/auth/setup", json={"password": "anotherpass"}).status_code == 409

        assert client.post("/api/auth/login", json={"password": "wrongpass"}).status_code == 401
        assert client.post("/api/auth/login", json={"password": "supersecret"}).status_code == 200


def test_password_change_invalidates_old_session(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        csrf = client.post("/api/auth/setup", json={"password": "supersecret"}).json()["csrf_token"]
        resp = client.post(
            "/api/auth/password",
            json={"old_password": "supersecret", "new_password": "newsecret1"},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 200
        csrf2 = resp.json()["csrf_token"]
        assert client.get("/api/dashboard").status_code == 200
        client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf2})
        assert client.post("/api/auth/login", json={"password": "supersecret"}).status_code == 401
        assert client.post("/api/auth/login", json={"password": "newsecret1"}).status_code == 200
