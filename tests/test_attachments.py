from dataclasses import replace
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

from app.core.context import AgentContext
from app.services import attachment_service as files
from app.services import conversations, video_jobs as jobs


def sample():
    buf = BytesIO()
    Image.new("RGB", (16, 16), "red").save(buf, "PNG")
    buf.seek(0)
    return UploadFile(file=buf, filename="demo.png")


def test_owner_and_conversation(chat, login):
    uid, cid, _ = chat
    before = AgentContext(uid, cid, "req-1")
    ctx = files.save_image(before, sample())
    assert before.attachment_id is None
    with files.open_image(ctx) as f:
        assert f.filename == "demo.png"
        assert f.file.read(4) == b"\x89PNG"

    other_cid = conversations.create_conversation(uid, "另一个会话")["conversation_id"]
    other_uid = login("owner28b")
    for invalid in (replace(ctx, user_id=other_uid),
                    replace(ctx, conversation_id=other_cid),
                    replace(ctx, attachment_id="../private")):
        with pytest.raises(HTTPException) as exc:
            with files.open_image(invalid):
                pytest.fail("不应打开附件")
        assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        files.save_image(replace(before, user_id=other_uid), sample())
    assert exc.value.status_code == 404


def test_expiry_and_cleanup(chat, monkeypatch):
    uid, cid, _ = chat
    monkeypatch.setattr(files, "time", lambda: 1000)
    ctx = files.save_image(AgentContext(uid, cid, "req-2"), sample())
    path = files.folder() / ctx.attachment_id
    monkeypatch.setattr(files, "time", lambda: 1000 + files.TTL_SECONDS)
    assert path.exists()
    with pytest.raises(HTTPException) as exc:
        with files.open_image(ctx):
            pytest.fail("过期后不应打开附件")
    assert exc.value.status_code == 404
    assert files.cleanup_expired() == 1
    assert not path.exists()
    assert files.cleanup_expired() == 0


def test_fake_png_rejected_before_stream(client, chat):
    _, _, url = chat
    response = client.post(url + "/chat/assistant",
                           files={"file": ("fake.png", b"not a png", "image/png")})
    assert response.status_code == 415
    with jobs.database() as db:
        assert db.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0
    assert not list(files.folder().iterdir())
