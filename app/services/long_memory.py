from typing import Literal
from app.services.video_jobs import database

PreferenceKey = Literal["answer_style", "report_order"]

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
    def __init__(self,db):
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