from dataclasses import dataclass


@dataclass(frozen=True)
class AgentContext:
    user_id: str
    conversation_id: str
    request_id: str
    attachment_id: str | None = None
    is_video: bool = False
    video_batch: int | None = None
    retry_allowed: bool = False
