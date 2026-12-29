import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO
from uuid import uuid4

# 验收进程可显式指定一次性目录，避免其 Worker 领取日常使用中的任务。
DATA_DIR = Path(os.environ.get("BIANYING_RUNTIME_DIR") or Path(__file__).resolve().parents[2] / "data")
VIDEO_DIR = DATA_DIR / "videos"
MAX_ATTEMPTS = 3


@contextmanager
def database():
    with closing(
        sqlite3.connect(
            DATA_DIR / "video_jobs.sqlite3",
            timeout=5,
        )
    ) as conn:
        conn.row_factory = sqlite3.Row

        conn.execute("PRAGMA foreign_keys = ON")

        with conn:
            yield conn


def init_video_jobs():
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    with database() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS video_jobs (
                job_id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                model TEXT NOT NULL CHECK (model IN ('d3', 'aigvdet')),
                status TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
                attempts INTEGER NOT NULL DEFAULT 0,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def enqueue_video(
    upload: BinaryIO,
    filename: str,
    model: str,
    user_id: str,
) -> str:
    job_id = uuid4().hex
    path = VIDEO_DIR / f"{job_id}.mp4"

    output = path.open("xb")

    try:
        with output:
            copyfileobj(upload, output)

        with database() as conn:
            conn.execute("""
                INSERT INTO video_jobs (
                    job_id,
                    filename,
                    model,
                    user_id
                )
                VALUES (?, ?, ?, ?)
            """, (
                job_id,
                filename,
                model,
                user_id,
            ))

    except Exception:
        path.unlink(missing_ok=True)
        raise

    return job_id

def get_video_job(job_id: str, user_id: str):
    with database() as conn:
        row = conn.execute("""
            SELECT *
            FROM video_jobs
            WHERE job_id = ?
              AND user_id = ?
        """, (job_id, user_id)).fetchone()

    if row is None:
        return None

    job = dict(row)

    result_json = job.pop("result_json")

    job["result"] = (
        json.loads(result_json)
        if result_json is not None
        else None
    )

    return job

def claim_video_job():
    with database() as conn:
        return conn.execute("""
            UPDATE video_jobs
            SET status = 'running', attempts = attempts + 1
            WHERE job_id = (
                SELECT job_id FROM video_jobs
                WHERE status = 'queued' ORDER BY rowid LIMIT 1
            ) AND status = 'queued'
            RETURNING job_id, filename, model
        """).fetchone()


def finish_video_job(job_id: str, *, result_json=None, error=None):
    status = "failed" if error is not None else "succeeded"
    with database() as conn:
        conn.execute("""
            UPDATE video_jobs
            SET status = ?, result_json = ?, error = ?
            WHERE job_id = ? AND status = 'running'
        """, (status, result_json, error, job_id))


def recover_interrupted_jobs():
    with database() as conn:
        conn.execute("""
            UPDATE video_jobs
            SET status = 'failed', error = 'Worker 中断，可尝试重新排队'
            WHERE status = 'running'
        """)


def retry_video_job(job_id: str, user_id: str) -> bool:
    with database() as conn:
        updated = conn.execute("""
            UPDATE video_jobs
            SET status = 'queued',
                error = NULL
            WHERE job_id = ?
              AND user_id = ?
              AND status = 'failed'
              AND attempts < ?
        """, (
            job_id,
            user_id,
            MAX_ATTEMPTS,
        ))

        return updated.rowcount == 1
