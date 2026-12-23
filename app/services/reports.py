import json
from uuid import uuid4

from app.services.video_jobs import database


def init_reports():
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS image_reports (
                report_id TEXT PRIMARY KEY,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        for table in ("image_reports", "video_jobs"):
            columns = {
                row["name"]
                for row in conn.execute(
                    f"PRAGMA table_info({table})"
                )
            }

            if "user_id" not in columns:
                conn.execute(
                    f"ALTER TABLE {table} "
                    "ADD COLUMN user_id TEXT REFERENCES users(user_id)"
                )

        conn.execute(
            "DROP VIEW IF EXISTS detection_reports"
        )

        conn.execute("""
            CREATE VIEW detection_reports AS

            SELECT report_id,
                   'image' AS media_type,
                   NULL AS job_id,
                   created_at,
                   result_json,
                   user_id
            FROM image_reports

            UNION ALL

            SELECT 'video-' || job_id,
                   'video',
                   job_id,
                   created_at,
                   result_json,
                   user_id
            FROM video_jobs
            WHERE status = 'succeeded'
              AND result_json IS NOT NULL
        """)


def save_image_report(result: dict, user_id: str) -> str:
    report_id = "image-" + uuid4().hex

    with database() as conn:
        conn.execute("""
            INSERT INTO image_reports (
                report_id,
                result_json,
                user_id
            )
            VALUES (?, ?, ?)
        """, (
            report_id,
            json.dumps(result, ensure_ascii=False),
            user_id,
        ))

    return report_id


def list_reports(limit: int, user_id: str):
    with database() as conn:
        rows = conn.execute("""
            SELECT report_id,
                   media_type,
                   job_id,
                   created_at,
                   json_extract(result_json, '$.filename') AS filename,
                   json_extract(result_json, '$.model') AS model
            FROM detection_reports
            WHERE user_id = ?
            ORDER BY created_at DESC, report_id DESC
            LIMIT ?
        """, (user_id, limit)).fetchall()

    return [dict(row) for row in rows]


def get_report(report_id: str, user_id: str):
    with database() as conn:
        row = conn.execute("""
            SELECT report_id,
                   media_type,
                   job_id,
                   created_at,
                   result_json
            FROM detection_reports
            WHERE report_id = ?
              AND user_id = ?
        """, (report_id, user_id)).fetchone()

    if row is None:
        return None

    report = dict(row)

    report["result"] = json.loads(
        report.pop("result_json")
    )

    return report