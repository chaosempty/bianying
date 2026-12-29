"""用户明确发起的删除。仅按文字匹配，确认凭据不进入模型、消息或 MCP。"""
import re
import secrets
import time

from app.services import memory_index, memory_items
from app.services.long_memory import long_memory

FIELDS = {"兴趣": "interest", "技能": "skill", "项目": "project", "目标": "goal", "经验": "experience"}


def preview(user_id, conversation_id, text):
    command = re.fullmatch(r"(?:请)?(?:帮我)?(?:忘掉|忘记|删除记忆[:：]?)(?:关于)?(.*)",
                           memory_items.normalize(text))
    if not command:
        return None
    keyword = command[1]
    suffix = re.search(r"(?:这条|这项|的)(兴趣|技能|项目|目标|经验|记忆)$", keyword)
    field = None
    if suffix:
        keyword = keyword[:suffix.start()]
        field = FIELDS.get(suffix[1])
    keyword = keyword.strip("“”「」\"'《》")
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with long_memory.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        matches = conn.execute("""
            SELECT memory_id, version, field, value FROM memory_items
            WHERE user_id = ? AND (? IS NULL OR field = ?)
                AND ? != '' AND instr(normalized, ?) > 0 LIMIT 2
        """, (user_id, field, field, keyword, keyword)).fetchall()
        if len(matches) != 1:
            return {"text": ("匹配到多条记忆，请提供更完整的内容。" if matches
                             else "没有匹配到这条长期记忆。") + "未删除任何内容。"}
        row = matches[0]
        conn.execute("DELETE FROM memory_forget_requests WHERE expires_at <= ?", (now,))
        conn.execute("""
            INSERT INTO memory_forget_requests(token,user_id,conversation_id,memory_id,version,expires_at)
            VALUES (?,?,?,?,?,?)
        """, (token, user_id, conversation_id, row["memory_id"], row["version"], now + 300))
    label = next(k for k, v in FIELDS.items() if v == row["field"])
    return {"token": token, "text": f"确认删除这条长期记忆吗？\n{label} · {row['value']}\n已有聊天记录会保留。"}


def decide(user_id, conversation_id, token, accept):
    with long_memory.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute("""
            SELECT memory_id, version FROM memory_forget_requests
            WHERE token = ? AND user_id = ? AND conversation_id = ? AND expires_at > ?
        """, (token, user_id, conversation_id, int(time.time()))).fetchone()
        if not request:
            raise memory_items.MemoryConflict("确认已失效，请在原会话重新发起")
        conn.execute("DELETE FROM memory_forget_requests WHERE token = ?", (token,))
        if not accept:
            return False
        if not long_memory._delete(conn, user_id, request["memory_id"], request["version"]):
            raise memory_items.MemoryConflict("记忆已变化，请重新核对")
    memory_index.purge(user_id, request["memory_id"])
    return True
