from typing import Literal

from app.services import memory_index, memory_items as items
from app.services.memory_items import MemoryConflict
from app.services.video_jobs import database

PreferenceKey = Literal["answer_style", "report_order"]
ProfileKey = Literal["experience", "interest", "goal"]


# 用户只提交选项，实际写入模型提示词的句子由后端定义。
RULES = {
    "answer_style": {
        "concise": "回答尽量简短，优先写出关键点。",
        "detailed": "分步骤解释，并说明关键术语的含义。",
    },
    "report_order": {
        "conclusion_first": "解读报告时，先写一句结论，再列出依据与局限。",
        "evidence_first": "解读报告时，先列检测依据与局限，最后写结论。",
    },
}


class LongMemory:
    def __init__(self, db):
        self.db = db

    def init_table(self):
        with self.db() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_preferences (
                    user_id TEXT NOT NULL REFERENCES users(user_id)
                        ON DELETE CASCADE,
                    pref_key TEXT NOT NULL,
                    pref_value TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, pref_key)
                )
            """)

    def init_profiles(self):
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    field TEXT NOT NULL CHECK (field IN ('experience','interest','goal')),
                    value TEXT NOT NULL CHECK (length(trim(value)) BETWEEN 1 AND 80),
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, field)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_settings (
                    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
                    mode TEXT NOT NULL CHECK (mode IN ('off','review','auto')),
                    revision INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_suggestions (
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    field TEXT NOT NULL CHECK (field IN ('experience','interest','goal')),
                    value TEXT NOT NULL CHECK (length(trim(value)) BETWEEN 1 AND 80),
                    message_id INTEGER NOT NULL UNIQUE,
                    PRIMARY KEY (user_id, field)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_runs (
                    message_id INTEGER PRIMARY KEY REFERENCES messages(message_id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

            items.init_items(conn)

    @staticmethod
    def invalidate(conn, user_id: str):
        # 用户操作优先，迟到的提取结果不能恢复已删除的记忆。
        conn.execute("UPDATE memory_settings SET revision = revision + 1 WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM memory_runs WHERE user_id = ?", (user_id,))

    def list_items(self, user_id: str, *, limit=-1) -> list[dict]:
        with self.db() as conn:
            return items.list_items(conn, user_id, limit=limit)

    def profile(self, user_id: str) -> dict[str, str]:
        return items.legacy_profile(self.list_items(user_id))

    def needs_cleanup(self, user_id):
        with self.db() as conn:
            return conn.execute("SELECT 1 FROM memory_index_cleanup WHERE user_id = ?",
                                (user_id,)).fetchone() is not None

    def finish_cleanup(self, user_id):
        with self.db() as conn:
            conn.execute("DELETE FROM memory_index_cleanup WHERE user_id = ?", (user_id,))

    def chat_profile(self, user_id: str, question: str = "") -> dict:
        # 控制每次请求的上下文大小。只包含生效的值，不带内部 ID 或候选。
        grouped = {}
        rows = (memory_index.recall(self, user_id, question) if question
                else self.list_items(user_id, limit=10))
        for item in rows:
            grouped.setdefault(item["field"], []).append(item["value"])
        return {key: values[0] if len(values) == 1 else values for key, values in grouped.items()}

    @staticmethod
    def _legacy_row(conn, user_id, field):
        rows = items.field_rows(conn, user_id, field)
        if len(rows) > 1:
            raise MemoryConflict("该类别有多条记忆，请按条目 ID 操作")
        return rows[0] if rows else None

    def save_field(self, user_id: str, field: ProfileKey, value: str):
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = self._legacy_row(conn, user_id, field)
            if old:
                items.update_item(conn, user_id, old["memory_id"], old["version"], value)
            else:
                items.insert_item(conn, user_id, field, value)
            items.clear_related(conn, user_id, field, value)
            self.invalidate(conn, user_id)

    def add_item(self, user_id: str, field: items.Kind, value: str):
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = items.field_rows(conn, user_id, field)
            action, _ = items.choose_action(field, value, rows)
            if action == "UPDATE":
                raise MemoryConflict("该类别已有记忆，请先核对再编辑")
            if action == "NOOP":
                raise MemoryConflict("记忆为空或已存在")
            items.insert_item(conn, user_id, field, value)
            items.clear_related(conn, user_id, field, value)
            self.invalidate(conn, user_id)

    def edit_item(self, user_id, memory_id, version, value) -> bool:
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""
                SELECT field FROM memory_items WHERE user_id = ? AND memory_id = ?
            """, (user_id, memory_id)).fetchone()
            if not row:
                return False
            field = row["field"]
            duplicate = conn.execute("""
                SELECT 1 FROM memory_items
                WHERE user_id = ? AND field = ? AND normalized = ? AND memory_id != ?
            """, (user_id, field, items.normalize(value), memory_id)).fetchone()
            if duplicate or not items.normalize(value):
                raise MemoryConflict("记忆为空或已存在")
            items.update_item(conn, user_id, memory_id, version, value)
            items.clear_related(conn, user_id, field, value)
            self.invalidate(conn, user_id)
            return True

    def _delete(self, conn, user_id, memory_id, version=None) -> bool:
        rows = conn.execute("""
            SELECT memory_id, field, version, value FROM memory_items
            WHERE user_id = ? AND memory_id = ?
        """, (user_id, memory_id)).fetchall()
        action, target = items.choose_action(None, None, rows, delete_id=memory_id)
        if action != "DELETE":
            return False
        row = rows[0]
        if version is not None and version != row["version"]:
            raise MemoryConflict("记忆已更改，请刷新后核对")
        conn.execute("DELETE FROM memory_items WHERE user_id = ? AND memory_id = ?", (user_id, target))
        conn.execute("INSERT OR IGNORE INTO memory_index_cleanup(user_id) VALUES (?)", (user_id,))
        items.clear_related(conn, user_id, row["field"], row["value"])
        self.invalidate(conn, user_id)
        return True

    def forget_item(self, user_id: str, memory_id: int, version: int) -> bool:
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            removed = self._delete(conn, user_id, memory_id, version)
        if removed:
            memory_index.purge(user_id, memory_id)
        return removed

    def forget_field(self, user_id: str, field: ProfileKey) -> bool:
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._legacy_row(conn, user_id, field)
            removed = bool(row) and self._delete(conn, user_id, row["memory_id"])
        if removed:
            memory_index.purge(user_id, row["memory_id"])
        return removed

    def set_preference(self, user_id: str, key: PreferenceKey, value: str):
        if value not in RULES.get(key, {}):
            raise ValueError("该偏好不支持这个选项")

        with self.db() as conn:
            conn.execute("""
                INSERT INTO user_preferences (user_id, pref_key, pref_value)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id, pref_key) DO UPDATE SET
                    pref_value = excluded.pref_value,
                    updated_at = CURRENT_TIMESTAMP
            """, (user_id, key, value))

    def get_preferences(self, user_id: str) -> dict[str, str]:
        with self.db() as conn:
            rows = conn.execute("""
                SELECT pref_key, pref_value
                FROM user_preferences
                WHERE user_id = ?
                ORDER BY pref_key
            """, (user_id,)).fetchall()

        return {row["pref_key"]: row["pref_value"] for row in rows}

    def delete_preference(self, user_id: str, key: PreferenceKey) -> bool:
        with self.db() as conn:
            cursor = conn.execute("""
                DELETE FROM user_preferences
                WHERE user_id = ? AND pref_key = ?
            """, (user_id, key))
            return cursor.rowcount == 1

    def build_prompt(self, user_id: str) -> str:
        prefs = self.get_preferences(user_id)
        lines = []
        for key, value in prefs.items():
            rule = RULES.get(key, {}).get(value)
            if rule:
                lines.append("- " + rule)

        if not lines:
            return ""

        return (
            "\n用户保存的默认表达偏好（仅适用于表达方式）：\n"
            + "\n".join(lines)
            + "\n本轮有明确格式要求时优先使用本轮格式。"
            "不得改变检测分数、证据要求或工具调用规则。\n"
        )

long_memory = LongMemory(database)
