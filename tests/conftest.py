"""各测试使用独立的 SQLite、视频目录和登录会话。"""
import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services import video_jobs as jobs


@pytest.fixture
def client(tmp_path, monkeypatch):
    # 必须在进入 TestClient 的 lifespan 之前切换路径。
    monkeypatch.setattr(jobs, "DATA_DIR", tmp_path)
    monkeypatch.setattr(jobs, "VIDEO_DIR", tmp_path / "videos")
    monkeypatch.setattr(settings, "REDIS_ENABLED", False)
    monkeypatch.setattr(settings, "MEMORY_VECTOR_ENABLED", False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def login(client):
    def sign_in(name):
        data = {"username": name, "password": secrets.token_urlsafe(18)}
        client.post("/auth/register", json=data).raise_for_status()
        client.post("/auth/login", json=data).raise_for_status()
        with jobs.database() as db:
            return db.execute(
                "SELECT user_id FROM users WHERE username = ?", (name,)
            ).fetchone()["user_id"]

    return sign_in


@pytest.fixture
def chat(client, login):
    user_id = login("owner23")
    response = client.post("/conversations", json={"title": "故障恢复"})
    cid = response.raise_for_status().json()["conversation_id"]
    return user_id, cid, f"/conversations/{cid}"
