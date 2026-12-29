"""用 Redis 将一次请求的 AgentContext 交给受信任的本机 stdio 子进程。"""
import logging
import secrets
from contextlib import contextmanager
from time import time

from pydantic import TypeAdapter, ValidationError
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.context import AgentContext
from app.core.redis_client import client
from app.services.video_jobs import database


logger = logging.getLogger(__name__)
PREFIX = "bianying:v1:media-grant:"
TTL_SECONDS = 60
_context = TypeAdapter(AgentContext)


class GrantsDisabled(RuntimeError):
    """Redis 被显式禁用时禁止签发媒体票据。"""


def _check_owner(ctx: AgentContext):
    with database() as db:
        owner = db.execute("""
            SELECT 1 FROM conversations
            WHERE user_id = ? AND conversation_id = ?
        """, (ctx.user_id, ctx.conversation_id)).fetchone()
        if owner is None:
            raise PermissionError("会话不可用")
        if ctx.attachment_id is not None:
            table = "video_uploads" if ctx.is_video else "attachments"
            row = db.execute(f"""
                SELECT 1 FROM {table}
                WHERE attachment_id = ? AND user_id = ? AND conversation_id = ?
                  AND request_id = ? AND media_type = ? AND expires_at > ?
            """, (ctx.attachment_id, ctx.user_id, ctx.conversation_id,
                  ctx.request_id, "video" if ctx.is_video else "image", int(time()))).fetchone()
            if row is None:
                raise PermissionError("附件不可用")


@contextmanager
def issue(ctx: AgentContext):
    if not settings.REDIS_ENABLED:
        raise GrantsDisabled()
    _check_owner(ctx)
    ticket = secrets.token_urlsafe(32)
    key = PREFIX + ticket
    # NX 防止碰撞覆盖，EX 限制兑换时间。释放连接后才启动子进程。
    if not client.set(key, _context.dump_json(ctx), ex=TTL_SECONDS, nx=True):
        raise PermissionError("无法签发票据")
    try:
        yield ticket
    finally:
        # 正常路径已由 GETDEL 消费。子进程启动失败时立即撤销，失联时由 TTL 兜底。
        try:
            client.delete(key)
        except RedisError:
            logger.warning("媒体票据清理失败，等待 Redis 自动过期")


def consume(ticket: str) -> AgentContext:
    if not ticket or not settings.REDIS_ENABLED:
        raise PermissionError("媒体授权不可用")
    try:
        raw = client.getdel(PREFIX + ticket)
        if raw is None:
            raise PermissionError("票据已失效")
        ctx = _context.validate_json(raw, strict=True)
    except (RedisError, ValidationError, UnicodeError):
        raise PermissionError("媒体授权不可用") from None
    _check_owner(ctx)
    return ctx
