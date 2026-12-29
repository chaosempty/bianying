"""视频对话工作流，使用独立的临时数据库。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO

from fastapi import HTTPException, UploadFile
import pytest

from app.core.context import AgentContext
from app.services import attachment_service, chat_video, video_jobs as jobs
from app.tools import media_grant


def upload(ctx, name="test.mp4", data=b"\x00\x00\x00\x18ftypisom12345678"):
    return chat_video.save_video(ctx, UploadFile(file=BytesIO(data), filename=name))


def test_duplicate_and_partial_reuse(chat):
    uid, cid, _ = chat
    ctx = upload(AgentContext(uid, cid, "1"))
    renamed = upload(AgentContext(uid, cid, "2"), "renamed.mp4")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda x: chat_video.submit(x, "d3"), [ctx, renamed]))
    assert sum(r["created"] for r in results) == 1
    assert chat_video.submit(ctx, "both") == {"created": 1, "reused": 1}
    assert chat_video.submit(renamed, "both") == {"created": 0, "reused": 2}
    assert len(list(jobs.VIDEO_DIR.glob("*.mp4"))) == 2
    changed = upload(AgentContext(uid, cid, "3"), data=b"\x00\x00\x00\x18ftypisom87654321")
    assert chat_video.submit(changed, "d3")["created"] == 1


def test_video_grants_expiry_and_cleanup(chat, monkeypatch):
    uid, cid, _ = chat
    ctx = upload(AgentContext(uid, cid, "r1"))
    media_grant._check_owner(ctx)
    for invalid in [replace(ctx, is_video=False), replace(ctx, request_id="old")]:
        with pytest.raises(PermissionError):
            media_grant._check_owner(invalid)
    chat_video.submit(ctx, "d3")
    monkeypatch.setattr(chat_video, "time", lambda: 10**10)
    with pytest.raises(PermissionError):
        chat_video.submit(ctx, "d3")
    chat_video.cleanup_uploads()
    assert not (attachment_service.folder() / ctx.attachment_id).exists()
    assert next(jobs.VIDEO_DIR.glob("*.mp4")).read_bytes().endswith(b"12345678")


def test_batch_and_retry_guard(chat, client, login):
    uid, cid, url = chat
    ctx = AgentContext(uid, cid, "r")
    v = upload(ctx)
    chat_video.submit(v, "d3")
    jid = jobs.claim_video_job()["job_id"]
    jobs.finish_video_job(jid, error="模拟失败")
    retry = replace(ctx, video_batch=1, retry_allowed=True)
    assert chat_video.query(ctx, "retry") == {"error": "denied"}
    assert chat_video.query(replace(retry, retry_allowed=False), "retry") == {"error": "denied"}
    other = client.post("/conversations", json={"title": "另一个会话"}).json()["conversation_id"]
    assert client.get("/conversations/" + other + "/videos/latest").json() == []
    assert chat_video.query(replace(retry, conversation_id=other), "retry")["public"]["retried"] == 0
    chat_video.submit(v, "both")
    assert chat_video.query(retry, "retry")["public"]["retried"] == 0
    assert jobs.get_video_job(jid, uid)["status"] == "failed"
    assert len(client.get(url + "/videos/latest").json()) == 2
    stranger = login("other30_2")
    assert chat_video.query(replace(retry, user_id=stranger, video_batch=2), "retry")["public"]["retried"] == 0
    assert jobs.get_video_job(jid, uid)["status"] == "failed"


def test_video_validation(chat, monkeypatch):
    ctx = AgentContext(*chat[:2], "r1")
    with pytest.raises(HTTPException) as exc:
        upload(ctx, data=b"not a video")
    assert exc.value.status_code == 415
    monkeypatch.setattr(chat_video, "LIMIT", 12)
    with pytest.raises(HTTPException) as exc:
        upload(ctx)
    assert exc.value.status_code == 413
    assert not list(attachment_service.folder().iterdir())
