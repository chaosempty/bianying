"""本机 Redis 连接。短期记忆和媒体授权使用独立的键前缀。"""
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import settings


client = Redis(
    host="127.0.0.1",
    port=settings.REDIS_PORT,
    decode_responses=True,
    socket_connect_timeout=0.2,
    socket_timeout=0.2,
    retry=Retry(NoBackoff(), 0),
)
