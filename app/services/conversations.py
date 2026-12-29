from uuid import uuid4

from app.services.video_jobs import database
import json
from app.core.config import settings
from app.services.short_memory import memory

def init_conversations():
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL
                    REFERENCES users(user_id),
                title TEXT NOT NULL,
                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversation_reports (
                conversation_id TEXT NOT NULL
                    REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE,

                report_id TEXT NOT NULL,

                PRIMARY KEY (conversation_id, report_id)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,

                conversation_id TEXT NOT NULL
                    REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE,

                role TEXT NOT NULL
                    CHECK (role IN ('user', 'assistant')),

                content TEXT NOT NULL,

                created_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_history
            ON messages(conversation_id, message_id)
        """)

        # 老数据库也需要加列。历史消息没有保留的引用用空列表表示。
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        if "sources_json" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'")
        if "detections_json" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN detections_json TEXT NOT NULL DEFAULT '[]'")


def image_summary(reports):
    return [
        {"report_id": rid, "model": row["model"], "synthetic_score": row["synthetic_score"]}
        for rid, row in (reports or {}).items()
    ]


def public_message(row):
    item = dict(row)
    item["sources"] = json.loads(item.pop("sources_json"))
    detections = json.loads(item.pop("detections_json"))
    if detections:
        item["detections"] = detections
    return item


def create_conversation(user_id: str, title: str):
    conversation_id = uuid4().hex

    with database() as conn:
        conn.execute("""
            INSERT INTO conversations (
                conversation_id,
                user_id,
                title
            )
            VALUES (?, ?, ?)
        """, (
            conversation_id,
            user_id,
            title,
        ))

    return {
        "conversation_id": conversation_id,
        "title": title,
    }


def list_conversations(user_id: str):
    with database() as conn:
        rows = conn.execute("""
            SELECT conversation_id, title, created_at
            FROM conversations
            WHERE user_id = ?
            ORDER BY created_at DESC, rowid DESC
        """, (user_id,)).fetchall()
    return [dict(row) for row in rows]


def get_conversation(
    conversation_id: str,
    user_id: str,
) -> dict | None:
    with database() as conn:
        # 在同一个读事务中获取会话、报告和历史消息。
        conn.execute("BEGIN")
        session = conn.execute("""
            SELECT conversation_id, title, created_at
            FROM conversations
            WHERE conversation_id = ? AND user_id = ?
        """, (conversation_id, user_id)).fetchone()

        if session is None:
            return None

        reports = conn.execute("""
            SELECT r.report_id, r.media_type,
                   json_extract(r.result_json, '$.filename') AS filename,
                   json_extract(r.result_json, '$.model') AS model
            FROM conversation_reports cr
            JOIN detection_reports r ON r.report_id = cr.report_id
            WHERE cr.conversation_id = ? AND r.user_id = ?
            ORDER BY cr.rowid ASC
        """, (conversation_id, user_id)).fetchall()

        messages = conn.execute("""
            SELECT message_id, role, content, created_at, sources_json, detections_json
            FROM messages
            WHERE conversation_id = ?
            ORDER BY message_id ASC
        """, (conversation_id,)).fetchall()

    return {
        **dict(session),
        "reports": [dict(row) for row in reports],
        "messages": [public_message(row) for row in messages],
    }

def get_chat_context(conversation_id: str, user_id: str) -> dict | None:
    # 先检查会话归属。SQLite 读事务结束后才访问 Redis。
    with database() as conn:
        conn.execute("BEGIN")
        row = conn.execute("""
            SELECT COALESCE((
                SELECT MAX(message_id) FROM messages
                WHERE conversation_id = c.conversation_id
            ), 0) AS latest
            FROM conversations c
            WHERE c.conversation_id = ? AND c.user_id = ?
        """, (conversation_id, user_id)).fetchone()

        if row is None:
            return None

        last_id = row["latest"]
        reports = conn.execute("""
            SELECT cr.report_id
            FROM conversation_reports cr
            JOIN detection_reports r ON r.report_id = cr.report_id
            WHERE cr.conversation_id = ? AND r.user_id = ?
            ORDER BY cr.rowid DESC
            LIMIT ?
        """, (conversation_id, user_id, settings.REPORT_LIMIT)).fetchall()

    messages, source = memory.read_window(user_id, conversation_id, last_id)
    if messages is None:
        with database() as conn:
            rows = conn.execute("""
                SELECT m.role, m.content
                FROM messages m
                JOIN conversations c ON c.conversation_id = m.conversation_id
                WHERE m.conversation_id = ? AND c.user_id = ?
                  AND m.message_id <= ?
                ORDER BY m.message_id DESC
                LIMIT ?
            """, (
                conversation_id, user_id, last_id, settings.HISTORY_MESSAGE_LIMIT
            )).fetchall()
        messages = [dict(row) for row in reversed(rows)]
        if source not in {"offline", "disabled"}:
            memory.write_window(user_id, conversation_id, last_id, messages)

    return {
        "last_id": last_id,
        "reports": [dict(row) for row in reversed(reports)],
        "messages": messages,
        "memory_source": source,
    }


def earlier_messages(conversation_id, user_id, last_id, offset):
    """只为摘要提取短期窗口之前的几轮，沿用本次请求读取的消息边界。"""
    with database() as conn:
        rows = conn.execute("""
            SELECT m.role, substr(m.content, 1, 120) AS content
            FROM messages m JOIN conversations c ON c.conversation_id = m.conversation_id
            WHERE m.conversation_id = ? AND c.user_id = ? AND m.message_id <= ?
            ORDER BY m.message_id DESC LIMIT 12 OFFSET ?
        """, (conversation_id, user_id, last_id, offset)).fetchall()
    return [dict(row) for row in reversed(rows)]


def bind_report(
    conversation_id: str,
    report_id: str,
    user_id: str,
):
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")

        match = conn.execute("""
            SELECT 1
            FROM conversations c
            JOIN detection_reports r
                ON r.user_id = c.user_id
            WHERE c.conversation_id = ?
              AND r.report_id = ?
              AND c.user_id = ?
        """, (
            conversation_id,
            report_id,
            user_id,
        )).fetchone()

        if match is None:
            return False

        conn.execute("""
            INSERT INTO conversation_reports (
                conversation_id,
                report_id
            )
            VALUES (?, ?)
            ON CONFLICT(
                conversation_id,
                report_id
            ) DO NOTHING
        """, (
            conversation_id,
            report_id,
        ))

    return True

def save_turn(
    conversation_id: str,
    user_id: str,
    question: str,
    answer: str,
    last_id: int,
    image_reports: dict[str, dict] | None = None,
    sources: list[dict] | None = None,
    followup: tuple[str, str] | None = None,
) -> int | None:


    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")

        row = conn.execute("""
            SELECT COALESCE((
                SELECT MAX(message_id)
                FROM messages
                WHERE conversation_id = c.conversation_id
            ), 0) AS latest

            FROM conversations c

            WHERE conversation_id = ?
              AND user_id = ?
        """, (
            conversation_id,
            user_id,
        )).fetchone()

        if row is None or row["latest"] != last_id:
            return None

        for report_id, data in (image_reports or {}).items():
            conn.execute("""
                INSERT INTO image_reports (report_id, result_json, user_id)
                VALUES (?, ?, ?)
            """, (report_id, json.dumps(data, ensure_ascii=False), user_id))

            conn.execute("""
                INSERT INTO conversation_reports (conversation_id, report_id)
                VALUES (?, ?)
            """, (conversation_id, report_id))



        conn.executemany("""
            INSERT INTO messages (conversation_id, role, content, sources_json, detections_json)
            VALUES (?, ?, ?, ?, ?)
        """, [
            (conversation_id, "user", question, "[]", "[]"),
            (conversation_id, "assistant", answer, json.dumps(sources or [], ensure_ascii=False),
             json.dumps(image_summary(image_reports), ensure_ascii=False)),
        ])

        new_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        if followup is not None:
            from app.services.video_followup import activate
            request_id, llm = followup
            activate(conn, user_id, conversation_id, new_id, question, request_id, llm)

    return new_id
