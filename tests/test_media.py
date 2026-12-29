"""默认离线测试使用 Redis 替身。真实 Redis / 权重用例显式启用。"""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
from threading import Barrier
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from redis.exceptions import ConnectionError as RedisConnectionError

from mcp.shared.memory import create_connected_server_and_client_session

from app.agents.media_server import build_server
from app.core.config import settings
from app.core.context import AgentContext
from app.services import attachment_service as files, conversations
from app.services.report_review import PROFILES
from app.services.reports import save_image_report
from app.tools import media_client, media_grant


def task(name, **args):
    return [({"id": "t1", "function": {"name": name}}, args)]


@pytest.fixture
def grants(chat, monkeypatch):
    monkeypatch.setattr(settings, "REDIS_ENABLED", True)
    redis = Mock()
    monkeypatch.setattr(media_grant, "client", redis)
    return redis


def test_discovery_without_grant_cannot_access_media():
    async def check():
        async with create_connected_server_and_client_session(build_server(None)) as session:
            tools = (await session.list_tools()).tools
            assert {t.name for t in tools} == media_client.MEDIA_NAMES
            for t in tools:
                args = {"detector": "both"} if t.name == "detect_image" else {}
                result = await session.call_tool(t.name, arguments=args)
                assert result.structuredContent == {"error": "denied"}

    asyncio.run(check())


def test_ticket_serialization_replay_and_cleanup(chat, grants):
    ctx = AgentContext(*chat[:2], "r1")
    with media_grant.issue(ctx) as ticket:
        key = media_grant.PREFIX + ticket
        payload = grants.set.call_args.args[1]
        grants.set.assert_called_once_with(key, payload, ex=60, nx=True)
        grants.getdel.side_effect = [payload, None]
        assert media_grant.consume(ticket) == ctx
        with pytest.raises(PermissionError):
            media_grant.consume(ticket)
        grants.getdel.assert_called_with(key)
    grants.delete.assert_called_once_with(key)


def test_revoke_if_child_cannot_start(chat, grants):
    with pytest.raises(OSError):
        with media_grant.issue(AgentContext(*chat[:2], "r1")) as ticket:
            raise OSError("子进程启动失败")
    grants.delete.assert_called_once_with(media_grant.PREFIX + ticket)


def test_collision_does_not_delete_another_grant(chat, grants):
    grants.set.return_value = False
    with pytest.raises(PermissionError):
        with media_grant.issue(AgentContext(*chat[:2], "r1")):
            pytest.fail("冲突的票据不可用")
    grants.delete.assert_not_called()


def test_invalid_payload(chat, grants):
    grants.getdel.return_value = '{"conversation_id":"only"}'
    with pytest.raises(PermissionError):
        media_grant.consume("bad")


def test_redis_outage_never_bypasses_grants(chat, grants, monkeypatch):
    ctx = AgentContext(*chat[:2], "r1")
    connect = Mock()
    monkeypatch.setattr(media_client.mcp_adapter, "connect_mcp", connect)
    grants.set.side_effect = RedisConnectionError("internal")
    with pytest.raises(HTTPException) as exc:
        media_client.run_media(ctx, task("read_reports"), {})
    assert exc.value.status_code == 503
    assert "Redis" in exc.value.detail and "internal" not in exc.value.detail
    monkeypatch.setattr(settings, "REDIS_ENABLED", False)
    with pytest.raises(HTTPException, match="REDIS_ENABLED"):
        media_client.run_media(ctx, task("read_reports"), {})
    connect.assert_not_called()


def test_wrong_owner_and_request(chat, login, grants):
    uid, cid, _ = chat
    buf = BytesIO()
    Image.new("RGB", (16, 16)).save(buf, "PNG")
    own = files.save_image(AgentContext(uid, cid, "r1"),
                           UploadFile(file=buf, filename="a.png"))
    other = login("another29")
    other_cid = conversations.create_conversation(other, "另一个会话")["conversation_id"]
    for invalid in [replace(own, user_id=other), replace(own, request_id="stale"),
                    replace(own, user_id=other, conversation_id=other_cid)]:
        with pytest.raises(PermissionError):
            with media_grant.issue(invalid):
                pytest.fail("无权签发")
    grants.set.assert_not_called()


@pytest.fixture
def real_redis(chat, monkeypatch):
    if os.getenv("BIANYING_TEST_REDIS") != "1":
        pytest.skip("需设置 BIANYING_TEST_REDIS=1")
    monkeypatch.setattr(settings, "REDIS_ENABLED", True)
    assert media_grant.client.ping()
    return media_grant.client


def test_redis_concurrent_consume_and_expiry(chat, real_redis):
    ctx = AgentContext(*chat[:2], "r1")
    barrier = Barrier(2)

    def use(ticket):
        barrier.wait(timeout=5)
        try:
            return media_grant.consume(ticket)
        except PermissionError:
            return None

    with media_grant.issue(ctx) as ticket:
        key = media_grant.PREFIX + ticket
        assert 0 < real_redis.ttl(key) <= 60
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(use, [ticket, ticket]))
        assert results.count(ctx) == results.count(None) == 1
        assert not real_redis.exists(key)
    with media_grant.issue(ctx) as expired:
        real_redis.expire(media_grant.PREFIX + expired, 0)
        with pytest.raises(PermissionError):
            media_grant.consume(expired)


def test_stdio_compare_different_files(chat, real_redis):
    uid, cid, _ = chat
    for model, digest in [("CNNDetection", "a" * 64), ("UniversalFakeDetect", "b" * 64)]:
        rid = save_image_report({
            "filename": "private.png", "model": model, "synthetic_score": 0.95,
            "input_sha256": digest, "profile": PROFILES[model],
        }, uid)
        assert conversations.bind_report(cid, rid, uid)
    ctx = AgentContext(uid, cid, "r3")
    result = media_client.run_media(ctx, task("compare_reports"), {})["t1"]
    assert result["relation"] == "insufficient"
    assert "文件内容不同" in result["reason"]
    assert "private.png" not in str(result) and "input_sha256" not in str(result)
