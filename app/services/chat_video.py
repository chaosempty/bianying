"""对话视频的暂存、去重和任务归属。推理仍交给现有 video_worker。"""
import json
import re
from dataclasses import replace
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile
from time import time
from uuid import uuid4

from fastapi import HTTPException, UploadFile

from app.core.context import AgentContext

from app.services import attachment_service as files, video_jobs as jobs
from app.services.report_review import describe


LIMIT = 100 * 1024 * 1024


def init_chat_videos():
    with jobs.database() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS video_uploads (
                attachment_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(user_id),
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id),
                request_id TEXT NOT NULL, filename TEXT NOT NULL,
                media_type TEXT NOT NULL CHECK (media_type='video'),
                size_bytes INTEGER NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat_video_jobs (
                job_id TEXT PRIMARY KEY REFERENCES video_jobs(job_id),
                conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE,
                digest TEXT NOT NULL,
                model TEXT NOT NULL,
                batch INTEGER NOT NULL,
                UNIQUE (conversation_id, digest, model)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_chat_batch
            ON chat_video_jobs(conversation_id, batch)
        """)
        # Worker 执行 UPDATE 时，在同一个事务中把成功报告绑定到原会话。
        db.execute("""
            CREATE TRIGGER IF NOT EXISTS bind_video_on_success
            AFTER UPDATE OF status ON video_jobs
            WHEN NEW.status = 'succeeded' AND NEW.result_json IS NOT NULL
            BEGIN
                INSERT OR IGNORE INTO conversation_reports (conversation_id, report_id)
                SELECT link.conversation_id, 'video-' || NEW.job_id
                FROM chat_video_jobs link
                JOIN conversations c ON c.conversation_id = link.conversation_id
                WHERE link.job_id = NEW.job_id AND c.user_id = NEW.user_id;
            END
        """)

    from app.services.video_followup import init_flows
    init_flows()
    cleanup_uploads()


def cleanup_uploads():
    now = int(time())
    with jobs.database() as db:
        ids = db.execute(
            "SELECT attachment_id FROM video_uploads WHERE expires_at<=?", (now,)
        ).fetchall()
    for row in ids:
        aid = row["attachment_id"]
        if not re.fullmatch(r"[0-9a-f]{32}", aid):
            continue
        try:
            (files.folder() / aid).unlink(missing_ok=True)
        except OSError:
            continue
        with jobs.database() as db:
            db.execute("DELETE FROM video_uploads WHERE attachment_id=?", (aid,))


def save_video(ctx: AgentContext, upload: UploadFile) -> AgentContext:
    name = Path(upload.filename or "").name
    if Path(name).suffix.lower() != ".mp4" or len(name) > 255:
        raise HTTPException(415, "请上传 MP4")
    if upload.size is not None and upload.size > LIMIT:
        raise HTTPException(413, "视频不能超过 100 MiB")
    cleanup_uploads()
    aid = uuid4().hex
    path = files.folder() / aid
    total = 0
    upload.file.seek(0)
    try:
        with path.open("xb") as out:
            while chunk := upload.file.read(1024 * 1024):
                if total == 0 and chunk[4:8] != b"ftyp":
                    raise HTTPException(415, "请检查 MP4 文件头")
                total += len(chunk)
                if total > LIMIT:
                    raise HTTPException(413, "视频不能超过 100 MiB")
                out.write(chunk)
        if total < 12:
            raise HTTPException(415, "视频文件为空或不完整")
        now = int(time())
        with jobs.database() as db:
            saved = db.execute("""
                INSERT INTO video_uploads (attachment_id, user_id, conversation_id,
                    request_id, filename, media_type, size_bytes, created_at, expires_at)
                SELECT ?, user_id, conversation_id, ?, ?, 'video', ?, ?, ?
                FROM conversations WHERE user_id = ? AND conversation_id = ?
            """, (aid, ctx.request_id, name, total, now, now + files.TTL_SECONDS,
                  ctx.user_id, ctx.conversation_id))
            if saved.rowcount != 1:
                raise HTTPException(404, "会话不存在")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return replace(ctx, attachment_id=aid, is_video=True)


def latest_batch(uid, cid):
    with jobs.database() as db:
        return db.execute("""
            SELECT MAX(l.batch) FROM chat_video_jobs l
            JOIN conversations c ON c.conversation_id=l.conversation_id
            WHERE c.user_id=? AND l.conversation_id=?
        """, (uid, cid)).fetchone()[0]


def submit(ctx: AgentContext, detector: str):
    if not ctx.is_video or not re.fullmatch(r"[0-9a-f]{32}", ctx.attachment_id or ""):
        raise PermissionError("本轮没有视频")
    uid, cid = ctx.user_id, ctx.conversation_id
    with jobs.database() as db:
        row = db.execute("""
            SELECT a.filename FROM video_uploads a
            JOIN conversations c ON c.conversation_id=a.conversation_id AND c.user_id=a.user_id
            WHERE a.attachment_id=? AND a.user_id=? AND a.conversation_id=?
              AND a.request_id=? AND a.media_type='video' AND a.expires_at>?
        """, (ctx.attachment_id, uid, cid, ctx.request_id, int(time()))).fetchone()
    if row is None:
        raise PermissionError("视频附件不可用")
    source = files.folder() / ctx.attachment_id
    with source.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()

    models = ("d3", "aigvdet") if detector == "both" else (detector,)
    prepared = {}
    keep = set()
    try:
        # 先准备文件，避免在持有 SQLite 写锁时复制大视频。
        for model in models:
            jid = uuid4().hex
            prepared[model] = jid
            dest = jobs.VIDEO_DIR / f"{jid}.mp4"
            try:
                # 检测器只读文件。硬链接让双模型共享内容，删除暂存名不影响 Worker。
                dest.hardlink_to(source)
            except OSError:
                copyfile(source, dest)
        with jobs.database() as db:
            db.execute("BEGIN IMMEDIATE")
            batch = db.execute("""
                SELECT COALESCE(MAX(batch), 0) + 1 FROM chat_video_jobs
                WHERE conversation_id=?
            """, (cid,)).fetchone()[0]
            for model, jid in prepared.items():
                hit = db.execute("""
                    UPDATE chat_video_jobs SET batch=?
                    WHERE conversation_id=? AND digest=? AND model=?
                """, (batch, cid, digest, model))
                if hit.rowcount:
                    continue
                db.execute("""
                    INSERT INTO video_jobs (job_id, filename, model, user_id)
                    VALUES (?, ?, ?, ?)
                """, (jid, row["filename"], model, uid))
                db.execute("""
                    INSERT INTO chat_video_jobs (job_id, conversation_id, digest, model, batch)
                    VALUES (?, ?, ?, ?, ?)
                """, (jid, cid, digest, model, batch))
                keep.add(jid)
            # 和 for 同级，仍在 with jobs.database() 内。复用的任务也会被记录。
            from app.services.video_followup import capture
            capture(db, ctx, batch)
    except Exception:
        keep.clear()
        raise
    finally:
        for jid in set(prepared.values()) - keep:
            (jobs.VIDEO_DIR / f"{jid}.mp4").unlink(missing_ok=True)
    return {"created": len(keep), "reused": len(models) - len(keep)}


def snapshot(uid, cid, batch, *, result=False):
    with jobs.database() as db:
        rows = db.execute("""
            SELECT j.status, j.model, j.attempts, j.result_json
            FROM chat_video_jobs l JOIN video_jobs j ON j.job_id=l.job_id
            JOIN conversations c ON c.conversation_id=l.conversation_id
            WHERE l.conversation_id=? AND c.user_id=? AND j.user_id=? AND l.batch=?
            ORDER BY j.model DESC
        """, (cid, uid, uid, batch)).fetchall()
    tasks = []
    for row in rows:
        task = {"model": row["model"], "status": row["status"],
                "attempts": row["attempts"], "limit": jobs.MAX_ATTEMPTS}
        if result and row["status"] == "succeeded" and row["result_json"]:
            task["signal"] = describe({
                "media_type": "video", "result": json.loads(row["result_json"])
            })
        tasks.append(task)
    return tasks


def query(ctx: AgentContext, action: str):
    uid, cid, batch = ctx.user_id, ctx.conversation_id, ctx.video_batch
    if ctx.attachment_id or batch is None:
        return {"error": "denied"}
    retried = 0
    if action == "retry":
        if not ctx.retry_allowed:
            return {"error": "denied"}
        with jobs.database() as db:
            retried = db.execute("""
                UPDATE video_jobs SET status='queued', error=NULL
                WHERE user_id=? AND status='failed' AND attempts<?
                AND job_id IN (
                    SELECT l.job_id FROM chat_video_jobs l
                    JOIN conversations c ON c.conversation_id=l.conversation_id
                    WHERE c.user_id=? AND l.conversation_id=? AND l.batch=?
                      AND l.batch=(SELECT MAX(batch) FROM chat_video_jobs WHERE conversation_id=?)
                )
            """, (uid, jobs.MAX_ATTEMPTS, uid, cid, batch, cid)).rowcount
    info = {"tasks": snapshot(uid, cid, batch, result=action == "result")}
    if action == "retry":
        info["retried"] = retried
    return {"public": info}
