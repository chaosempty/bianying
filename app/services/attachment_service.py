import logging
import re
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from time import time
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image

from app.core.context import AgentContext
from app.services import video_jobs as jobs


log = logging.getLogger(__name__)
MAX_BYTES = 10 * 1024 * 1024
TTL_SECONDS = 30 * 60
FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}


def folder() -> Path:
    return jobs.DATA_DIR / "attachments"


def init_attachments():
    folder().mkdir(parents=True, exist_ok=True)
    with jobs.database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS attachments (
                attachment_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
                request_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type = 'image'),
                size_bytes INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_attachments_expiry
            ON attachments(expires_at)
        """)


def _read_image(file: UploadFile) -> tuple[str, bytes]:
    name = Path(file.filename or "").name
    expected = FORMATS.get(Path(name).suffix.lower())
    if not expected or len(name) > 255:
        raise HTTPException(415, "请选择有效的 JPG 或 PNG 图片")
    if file.size is not None and file.size > MAX_BYTES:
        raise HTTPException(413, "图片不能超过 10 MiB")

    file.file.seek(0)
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "图片不能超过 10 MiB")

    try:
        with Image.open(BytesIO(data)) as image:
            if image.format != expected:
                raise HTTPException(415, "图片内容与扩展名不符")
            if image.width * image.height > 20_000_000:
                raise HTTPException(413, "图片分辨率过高")
            image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(415, "图片损坏或无法读取") from None
    return name, data


def save_image(ctx: AgentContext, file: UploadFile) -> AgentContext:
    with jobs.database() as db:
        owner = db.execute("""
            SELECT 1 FROM conversations
            WHERE conversation_id = ? AND user_id = ?
        """, (ctx.conversation_id, ctx.user_id)).fetchone()
    if owner is None:
        raise HTTPException(404, "会话不存在")

    name, data = _read_image(file)
    cleanup_expired()
    aid = uuid4().hex
    path = folder() / aid
    now = int(time())
    output = path.open("xb")
    try:
        with output:
            output.write(data)
        with jobs.database() as db:
            db.execute("""
                INSERT INTO attachments (
                    attachment_id, user_id, conversation_id, request_id,
                    filename, media_type, size_bytes, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, 'image', ?, ?, ?)
            """, (aid, ctx.user_id, ctx.conversation_id, ctx.request_id,
                  name, len(data), now, now + TTL_SECONDS))
    except Exception:
        path.unlink(missing_ok=True)
        raise

    return replace(ctx, attachment_id=aid)


@contextmanager
def open_image(ctx: AgentContext):
    aid = ctx.attachment_id
    if not aid or not re.fullmatch(r"[0-9a-f]{32}", aid):
        raise HTTPException(404, "附件不存在或已过期")

    with jobs.database() as db:
        row = db.execute("""
            SELECT a.filename, a.size_bytes
            FROM attachments AS a
            JOIN conversations AS c
              ON c.conversation_id = a.conversation_id
             AND c.user_id = a.user_id
            WHERE a.attachment_id = ?
              AND a.user_id = ?
              AND a.conversation_id = ?
              AND a.media_type = 'image'
              AND a.expires_at > ?
        """, (aid, ctx.user_id, ctx.conversation_id, int(time()))).fetchone()

    if row is None:
        raise HTTPException(404, "附件不存在或已过期")
    try:
        stream = (folder() / aid).open("rb")
    except FileNotFoundError:
        raise HTTPException(404, "附件不存在或已过期") from None

    with stream:
        yield UploadFile(file=stream, filename=row["filename"], size=row["size_bytes"])


def cleanup_expired() -> int:
    now = int(time())
    with jobs.database() as db:
        rows = db.execute("""
            SELECT attachment_id FROM attachments WHERE expires_at <= ?
        """, (now,)).fetchall()

    count = 0
    for row in rows:
        aid = row["attachment_id"]
        if not re.fullmatch(r"[0-9a-f]{32}", aid):
            continue
        try:
            (folder() / aid).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("附件清理稍后重试 %s", type(exc).__name__)
            continue
        with jobs.database() as db:
            count += db.execute("""
                DELETE FROM attachments
                WHERE attachment_id = ? AND expires_at <= ?
            """, (aid, now)).rowcount
    return count
