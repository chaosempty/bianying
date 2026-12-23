from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.routers import (
    analyses,
    reports,
    auth,
    conversations,
)

from app.services.video_jobs import init_video_jobs
from app.services.reports import init_reports
from app.services.conversations import init_conversations
from app.routers import preferences
from app.services.long_memory import long_memory
from app.core.request_audit import RequestAudit


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_video_jobs()
    auth.init_users()
    init_reports()
    init_conversations()
    long_memory.init_table()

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


@app.get("/health")
def health():
    return {"status": "ok"}