"""聊天层先整批校验，再为一轮媒体调用打开一个私有 stdio 会话。"""
import asyncio
import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from threading import Lock

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.services import video_jobs as jobs
from app.core.telemetry import span
from app.tools import mcp_adapter
from app.tools.media_grant import issue, GrantsDisabled


logger = logging.getLogger(__name__)
MODULE = "app.agents.media_server"
MEDIA_NAMES = {
    "detect_image", "read_reports", "compare_reports",
    "submit_video", "video_status", "video_result", "retry_video",
}
# 限制单个 FastAPI 进程同时启动的视觉推理子进程数。
_image_lock = Lock()


@lru_cache(maxsize=1)
def get_media_tools():
    return asyncio.run(mcp_adapter.discover_tools(MODULE))


@asynccontextmanager
async def media_session(ctx):
    with issue(ctx) as ticket:
        env = {"BIANYING_MEDIA_TICKET": ticket,
               "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "2",
               "BIANYING_MEDIA_DATA": str(jobs.DATA_DIR.resolve())}
        async with mcp_adapter.connect_mcp(MODULE, env) as session:
            yield session


async def _run(ctx, batch):
    results = {}
    reports = {}
    async with asyncio.timeout(300 if ctx.attachment_id else 30):
        async with media_session(ctx) as session:
            for call, args in batch:
                name = call["function"]["name"]
                with span("tool", name):
                    result = await session.call_tool(name, arguments=args)
                    if result.isError:
                        raise RuntimeError("媒体工具执行失败")
                data = result.structuredContent
                if result.isError or not isinstance(data, dict):
                    raise RuntimeError("MCP 返回异常")
                if data.get("error"):
                    return {"error": data["error"]}
                public = data["public"]
                if name == "detect_image":
                    # 报告仅供后端保存。只向模型传递必要的检测字段。
                    reports.update(data["reports"])
                    public = {"detections": [
                        {k: row[k] for k in ("model", "synthetic_score", "score_direction")}
                        for row in public["detections"]
                    ]}
                results[call["id"]] = public
    return {"results": results, "reports": reports}


def run_media(ctx, batch, pending):
    if not batch:
        return {}
    try:
        if ctx.attachment_id and not ctx.is_video:
            with _image_lock:
                output = asyncio.run(_run(ctx, batch))
        else:
            output = asyncio.run(_run(ctx, batch))
    except GrantsDisabled as exc:
        raise HTTPException(503, "请在 .env 设置 REDIS_ENABLED=true 并重启后端，启用媒体授权") from exc
    except RedisError as exc:
        raise HTTPException(503, "无法连接 Redis 完成媒体授权，请检查 Redis 或使用完整启动模式") from exc
    except PermissionError as exc:
        raise HTTPException(403, "会话或附件不可用，请重新上传") from exc
    except TimeoutError as exc:
        raise HTTPException(504, "媒体工具等待超时，请稍后重试") from exc
    except Exception as exc:
        logger.warning("媒体 MCP 调用失败 %s", type(exc).__name__)
        raise HTTPException(503, "媒体工具暂时不可用，请检查 Redis 和本机检测服务后重试") from exc

    if output.get("error") == "timeout":
        raise HTTPException(504, "本机图片检测超时，请稍后重试")
    if output.get("error"):
        raise HTTPException(502, "附件不可用或工具执行失败")
    pending.update(output["reports"])
    return output["results"]
