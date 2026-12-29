from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.routers import (
    analyses,
    reports,
    auth,
    conversations,
    memories,
    preferences,
)

from app.services.video_jobs import init_video_jobs
from app.services.reports import init_reports
from app.services.conversations import init_conversations
from app.services.long_memory import long_memory
from app.core.request_audit import RequestAudit
from app.core.limits import WriteLimits, init_receipts
from app.services import attachment_service
from app.services.chat_video import init_chat_videos


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_video_jobs()
    auth.init_users()
    init_reports()
    init_conversations()
    init_receipts()
    app.state.limits = WriteLimits()
    attachment_service.init_attachments()
    init_chat_videos()
    attachment_service.cleanup_expired()
    long_memory.init_table()
    long_memory.init_profiles()



    yield


app = FastAPI(
    title="辨影",
    lifespan=lifespan,
)

app.add_middleware(RequestAudit)

app.include_router(auth.router)
app.include_router(analyses.router)
app.include_router(reports.router)
app.include_router(conversations.router)
app.include_router(preferences.router)
app.include_router(memories.router)


@app.get("/health")
def health():
    return {"status": "ok"}
