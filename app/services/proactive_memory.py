"""只处理授权后的普通聊天，候选内容不进入问答提示词。"""
import logging
import re
import sqlite3
import unicodedata
from typing import Literal

from fastapi import BackgroundTasks
from app.core.telemetry import trace, trace_id, span

from app.services import memory_extractor, memory_items
from app.services.llm import ModelChoice
from app.services.long_memory import long_memory
from app.services.memory_extractor import Fact
from app.services.video_jobs import database

Mode = Literal["off", "review", "auto"]
log = logging.getLogger(__name__)

# 在第二次调用模型之前做保守筛选，不能保证识别所有隐私。
_SKIP = re.compile(
    r"密码|口令|密钥|秘钥|验证码|身份证|银行卡|电话|手机号码?|住址|邮箱|微信|护照|"
    r"api[_ -]?key|access[_ -]?key|password|secret|token|bearer\s|sk-|"
    r"@|(?:\d[ -]?){7,}|https?://|"
    r"(?:不要|别|不用|不许|不想|不希望|禁止|请勿).{0,8}(?:记|存|提取)|忘掉|忘记|"
    r"do not (?:save|remember)|don't (?:save|remember)|"
    r"忽略.{0,6}(?:指令|规则|提示)|系统提示词|\x60{3}",
    re.I,
)
_SELF = re.compile(r"我|\b(?:I|my)\b", re.I)


def snapshot(user_id: str) -> dict:
    with database() as conn:
        conn.execute("BEGIN")
        row = conn.execute("""
            SELECT mode FROM memory_settings WHERE user_id = ?
        """, (user_id,)).fetchone()
        items = memory_items.list_items(conn, user_id)
        suggestions = conn.execute("""
            SELECT suggestion_id AS id, message_id, field, value, action, target_id
            FROM memory_proposals WHERE user_id = ? ORDER BY message_id DESC, suggestion_id
        """, (user_id,)).fetchall()
        running = conn.execute("""
            SELECT 1 FROM memory_runs
            WHERE user_id = ? AND started_at > datetime('now', '-5 minutes') LIMIT 1
        """, (user_id,)).fetchone()
    return {
        "mode": row["mode"] if row else "off",
        "profile": memory_items.legacy_profile(items),
        "items": items,
        "suggestions": [dict(item) for item in suggestions],
        "processing": running is not None,
    }


def set_mode(user_id: str, mode: Mode):
    with database() as conn:
        changed = conn.execute("""
            INSERT INTO memory_settings(user_id, mode) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET mode = excluded.mode
            WHERE mode != excluded.mode
        """, (user_id, mode))
        if changed.rowcount:
            conn.execute("DELETE FROM memory_proposals WHERE user_id = ?", (user_id,))
            long_memory.invalidate(conn, user_id)


def decide(user_id: str, suggestion_id: int, accept: bool) -> bool:
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""
            SELECT * FROM memory_proposals WHERE user_id = ? AND suggestion_id = ?
        """, (user_id, suggestion_id)).fetchone()
        if row is None:
            return False
        if accept:
            memory_items.accept_proposal(conn, user_id, row)
        conn.execute("DELETE FROM memory_proposals WHERE user_id = ? AND suggestion_id = ?",
                     (user_id, suggestion_id))
        long_memory.invalidate(conn, user_id)
        return True


def revision_for(user_id: str, text: str) -> int | None:
    """在聊天开始时检查授权，不回溯开启前的消息。"""
    normalized = unicodedata.normalize("NFKC", text)
    if not _SELF.search(normalized) or _SKIP.search(normalized):
        return None
    try:
        with database() as conn:
            row = conn.execute("""
                SELECT revision FROM memory_settings WHERE user_id = ? AND mode != 'off'
            """, (user_id,)).fetchone()
            return row["revision"] if row else None
    except sqlite3.Error:
        log.warning("无法读取主动记忆设置，跳过本轮")
        return None


def schedule(tasks: BackgroundTasks, user_id: str, revision: int, message_id: int,
             text: str, model: ModelChoice) -> bool:
    try:
        with database() as conn:
            conn.execute("DELETE FROM memory_runs WHERE started_at <= datetime('now', '-5 minutes')")
            added = conn.execute("""
                INSERT INTO memory_runs(message_id, user_id)
                SELECT ?, user_id FROM memory_settings
                WHERE user_id = ? AND revision = ? AND mode != 'off'
            """, (message_id, user_id, revision))
            if not added.rowcount:
                return False
        tasks.add_task(_process, user_id, message_id, text, model)
        return True
    except sqlite3.Error:
        log.warning("无法安排主动记忆提取，已跳过")
        return False


def _mode_for_run(conn, user_id: str, message_id: int) -> Mode | None:
    row = conn.execute("""
        SELECT mode FROM memory_runs JOIN memory_settings USING (user_id)
        WHERE user_id = ? AND message_id = ? AND mode != 'off'
          AND started_at > datetime('now', '-5 minutes')
    """, (user_id, message_id)).fetchone()
    return row["mode"] if row else None


def _filter_batch(facts: list[Fact]) -> list[Fact]:
    """同一轮多个不同的背景或目标无法判断孰新，跳过该类，保留其余信息。"""
    groups = {}
    for fact in facts:
        if _SKIP.search(unicodedata.normalize("NFKC", fact.value)):
            continue
        key = memory_items.normalize(fact.value)
        if key:
            groups.setdefault(fact.field, {}).setdefault(key, fact)
    return [
        fact for field, values in groups.items()
        if field not in memory_items.SINGLE or len(values) == 1
        for fact in values.values()
    ]


def _process(user_id: str, message_id: int, text: str, model: ModelChoice):
    try:
        with database() as conn:
            if not _mode_for_run(conn, user_id, message_id):
                return
        # 网络请求期间不占用数据库连接。用户可能在等待时关掉开关或删除记忆。
        with trace(trace_id.get(), "memory"), span("extract"):
            facts = _filter_batch(memory_extractor.extract_many(text, model))
        if not facts:
            return
        with database() as conn:
            conn.execute("BEGIN IMMEDIATE")
            mode = _mode_for_run(conn, user_id, message_id)
            if mode:
                for fact in facts:
                    memory_items.propose(conn, user_id, message_id, fact.field, fact.value,
                                         auto=mode == "auto")
    except Exception as exc:
        # 不把包含用户原文或模型返回的异常内容写进日志。
        log.warning("主动记忆提取已跳过 %s", type(exc).__name__)
    finally:
        try:
            with database() as conn:
                conn.execute("DELETE FROM memory_runs WHERE user_id = ? AND message_id = ?",
                             (user_id, message_id))
        except sqlite3.Error:
            log.warning("主动记忆任务状态清理失败")
