from typing import Literal

from pydantic import BaseModel, ValidationError

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import Settings, settings
from app.core.redis_client import client


class ChatLine(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class Window(BaseModel):
    last_id: int
    limit: int
    messages: list[ChatLine]


class ShortMemory:

    def __init__(
        self,
        client: Redis,
        config: Settings,
    ):
        self.client = client
        self.config = config

    @staticmethod
    def cache_key(
        user_id: str,
        conversation_id: str,
    ) -> str:

        return (
            f"bianying:v1:chat:"
            f"{user_id}:{conversation_id}"
        )

    def read_window(
        self,
        user_id: str,
        conversation_id: str,
        last_id: int,
    ):

        if not self.config.REDIS_ENABLED:
            return None, "disabled"

        key = self.cache_key(
            user_id,
            conversation_id,
        )

        try:
            raw = self.client.get(key)

            if raw is None:
                return None, "miss"

            window = Window.model_validate_json(raw)

            if (
                window.last_id != last_id
                or window.limit
                != self.config.HISTORY_MESSAGE_LIMIT
                or len(window.messages) > window.limit
            ):
                return None, "stale"

            return [
                line.model_dump()
                for line in window.messages
            ], "hit"

        except RedisError:
            return None, "offline"

        except (ValidationError, UnicodeError):
            return None, "invalid"

    def write_window(
        self,
        user_id: str,
        conversation_id: str,
        last_id: int,
        messages: list[dict],
    ) -> bool:

        if not self.config.REDIS_ENABLED:
            return False

        limit = self.config.HISTORY_MESSAGE_LIMIT

        try:
            window = Window(
                last_id=last_id,
                limit=limit,
                messages=[
                    ChatLine.model_validate(m)
                    for m in messages[-limit:]
                ],
            )

            return bool(
                self.client.set(
                    self.cache_key(
                        user_id,
                        conversation_id,
                    ),
                    window.model_dump_json(),
                    ex=self.config.MEMORY_TTL_SECONDS,
                )
            )

        except (
            RedisError,
            ValidationError,
            UnicodeError,
        ):
            return False

memory = ShortMemory(
    client=client,
    config=settings,
)
