"""记忆条目与候选的存储规则。调用方在同一事务内完成读取、决策和写入。"""
import time
import unicodedata
from typing import Literal

Kind = Literal["experience", "goal", "interest", "skill", "project"]
SINGLE = {"experience", "goal"}


class MemoryConflict(Exception):
    """目标已变化或旧接口无法确定要操作的条目。"""


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold()
    return "".join(text.split()).rstrip("。.!！")


def choose_action(field, value, rows, *, delete_id=None):
    """rows 已由调用方限制到当前用户和类别。只有显式删除请求能提供 delete_id。"""
    if delete_id is not None:
        if any(row["memory_id"] == delete_id for row in rows):
            return "DELETE", delete_id
        return "NOOP", None
    key = normalize(value)
    if not key or any(normalize(row["value"]) == key for row in rows):
        return "NOOP", None
    if field in SINGLE and rows:
        return "UPDATE", rows[0]["memory_id"]
    return "ADD", None


def init_items(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memory_items (
            memory_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
            field TEXT NOT NULL CHECK (field IN ('experience','goal','interest','skill','project')),
            value TEXT NOT NULL CHECK (length(trim(value)) BETWEEN 1 AND 80),
            normalized TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            updated_ns INTEGER NOT NULL,
            UNIQUE (user_id, field, normalized)
        )
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS one_current_value
        ON memory_items(user_id, field) WHERE field IN ('experience','goal')
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memory_proposals (
            suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
            message_id INTEGER NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('ADD','UPDATE')),
            target_id INTEGER REFERENCES memory_items(memory_id) ON DELETE CASCADE,
            expected_version INTEGER,
            field TEXT NOT NULL CHECK (field IN ('experience','goal','interest','skill','project')),
            value TEXT NOT NULL CHECK (length(trim(value)) BETWEEN 1 AND 80),
            normalized TEXT NOT NULL,
            UNIQUE (user_id, field, normalized),
            CHECK ((action = 'ADD' AND target_id IS NULL AND expected_version IS NULL)
                OR (action = 'UPDATE' AND target_id IS NOT NULL AND expected_version IS NOT NULL))
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memory_forget_requests (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
            conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
            memory_id INTEGER NOT NULL REFERENCES memory_items(memory_id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memory_index_cleanup (
            user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE
        )
    """)
    conn.execute("CREATE TABLE IF NOT EXISTS memory_migrations (name TEXT PRIMARY KEY)")
    if conn.execute("SELECT 1 FROM memory_migrations WHERE name = 'memory_items_v1'").fetchone():
        return

    # 只导入一次，防止重启时把用户删除的内容再写回来。旧建议始终保留为待确认。
    for row in conn.execute("SELECT user_id, field, value FROM user_profiles"):
        insert_item(conn, row["user_id"], row["field"], row["value"])
    for row in conn.execute("SELECT * FROM memory_suggestions"):
        propose(conn, row["user_id"], row["message_id"], row["field"], row["value"], auto=False)
    conn.execute("INSERT INTO memory_migrations(name) VALUES ('memory_items_v1')")


def list_items(conn, user_id, *, limit=-1) -> list[dict]:
    rows = conn.execute("""
        SELECT memory_id, field, value, version FROM memory_items WHERE user_id = ?
        ORDER BY field IN ('experience','goal') DESC, updated_ns DESC, memory_id DESC LIMIT ?
    """, (user_id, limit))
    return [dict(row) for row in rows]


def legacy_profile(items) -> dict[str, str]:
    profile = {}
    for item in items:
        if item["field"] in {"experience", "goal", "interest"}:
            profile.setdefault(item["field"], item["value"])
    return profile


def field_rows(conn, user_id, field):
    return conn.execute("""
        SELECT memory_id, version, value FROM memory_items WHERE user_id = ? AND field = ?
    """, (user_id, field)).fetchall()


def insert_item(conn, user_id, field, value):
    conn.execute("""
        INSERT INTO memory_items(user_id, field, value, normalized, updated_ns)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, field, value, normalize(value), time.time_ns()))


def update_item(conn, user_id, memory_id, version, value):
    changed = conn.execute("""
        UPDATE memory_items SET value = ?, normalized = ?, updated_ns = ?, version = version + 1
        WHERE user_id = ? AND memory_id = ? AND version = ?
    """, (value, normalize(value), time.time_ns(), user_id, memory_id, version))
    if not changed.rowcount:
        raise MemoryConflict("记忆已更改，请刷新后核对")


def clear_related(conn, user_id, field, value):
    # 同一兴趣的其他不同建议仍可操作。单值类别只有一个当前值。
    if field in SINGLE:
        conn.execute("DELETE FROM memory_proposals WHERE user_id = ? AND field = ?", (user_id, field))
    else:
        conn.execute("""
            DELETE FROM memory_proposals WHERE user_id = ? AND field = ? AND normalized = ?
        """, (user_id, field, normalize(value)))


def propose(conn, user_id, message_id, field, value, *, auto):
    rows = field_rows(conn, user_id, field)
    action, target = choose_action(field, value, rows)
    if action == "NOOP":
        return

    key = normalize(value)
    if field in SINGLE:
        # 较早的一轮可能更晚返回，不能替换较新一轮的建议。
        old = conn.execute("""
            SELECT message_id, normalized FROM memory_proposals WHERE user_id = ? AND field = ?
        """, (user_id, field)).fetchone()
        if old and (old["message_id"] >= message_id or old["normalized"] == key):
            return
        clear_related(conn, user_id, field, value)

    if action == "ADD" and auto:
        insert_item(conn, user_id, field, value)
        return

    version = rows[0]["version"] if target is not None else None
    conn.execute("""
        INSERT INTO memory_proposals
            (user_id, message_id, action, target_id, expected_version, field, value, normalized)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, field, normalized) DO NOTHING
    """, (user_id, message_id, action, target, version, field, value, key))


def accept_proposal(conn, user_id, proposal):
    field, value = proposal["field"], proposal["value"]
    action, target = choose_action(field, value, field_rows(conn, user_id, field))
    if action != proposal["action"] or target != proposal["target_id"]:
        raise MemoryConflict("建议对应的记忆已变化，请刷新后核对")
    if action == "UPDATE":
        update_item(conn, user_id, target, proposal["expected_version"], value)
    else:
        insert_item(conn, user_id, field, value)
