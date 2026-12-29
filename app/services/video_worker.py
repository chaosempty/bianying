import logging
import sqlite3
from contextlib import closing
from time import sleep, perf_counter
from app.core.telemetry import trace, record

from app.detectors.video_frames import InvalidVideoError
from app.services.video_detection import run_video_detection
from app.services.video_jobs import (
    DATA_DIR,
    database,
    VIDEO_DIR,
    claim_video_job,
    finish_video_job,
    init_video_jobs,
    recover_interrupted_jobs,
)


def run_worker():
    init_video_jobs()

    with closing(sqlite3.connect(DATA_DIR / "video_worker.sqlite3", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                raise SystemExit("视频 Worker 已在运行") from None
            raise

        recover_interrupted_jobs()
        from app.services import video_followup
        video_followup.init_flows()
        video_followup.recover()
        print("视频 Worker 已启动", flush=True)

        while True:
            explained = video_followup.run_one()
            job = claim_video_job()
            if job is None:
                if not explained:
                    sleep(1)
                continue

            job_id = job["job_id"]
            with database() as db:
                origin = db.execute("SELECT request_id FROM video_origins WHERE job_id=?",
                                    (job_id,)).fetchone()
            started = perf_counter()
            status = "failed"
            try:
                result = run_video_detection(
                    VIDEO_DIR / f"{job_id}.mp4",
                    job["filename"],
                    job["model"],
                )
            except InvalidVideoError as exc:
                finish_video_job(job_id, error=str(exc))
            except Exception:
                logging.error("视频任务失败，模型 %s", job["model"])
                finish_video_job(job_id, error="检测失败，请查看 Worker 日志")
            else:
                finish_video_job(job_id, result_json=result.model_dump_json())
                status = "succeeded"
            if origin:
                with trace(origin["request_id"], "worker"):
                    record("detector", started=started, name=job["model"], status=status)


if __name__ == "__main__":
    try:
        run_worker()
    except KeyboardInterrupt:
        print("\n视频 Worker 已停止")
