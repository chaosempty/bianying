"""同步聊天在工作线程中调用。只缓存工具说明，每次 stdio 会话用完即关闭。"""
import asyncio
import sys
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from threading import Lock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from app.core.telemetry import span


ROOT = Path(__file__).resolve().parents[2]
_discovery_lock = Lock()


@asynccontextmanager
async def connect_mcp(module="app.agents.knowledge_server", env=None):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-B", "-m", module],
        env=env,
        cwd=str(ROOT),
    )
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            yield session


async def discover_tools(module="app.agents.knowledge_server") -> list[dict]:
    async with asyncio.timeout(30):
        async with connect_mcp(module) as session:
            result = await session.list_tools()
            return [
                {
                    "type": "function",
                    "function": {
                        "name": item.name,
                        "description": item.description or "",
                        "parameters": item.inputSchema,
                    },
                }
                for item in result.tools
            ]


async def call_mcp_tool(name: str, arguments: dict) -> dict:
    async with asyncio.timeout(30):
        async with connect_mcp() as session:
            with span("tool", name):
                result = await session.call_tool(name, arguments=arguments)
                if result.isError:
                    raise RuntimeError("知识工具执行失败")
            if result.isError or not isinstance(result.structuredContent, dict):
                raise RuntimeError("MCP 未返回有效的结构化结果")
            return result.structuredContent


@lru_cache(maxsize=1)
def _cached_tools():
    return asyncio.run(discover_tools())


def get_mcp_tools() -> list[dict]:
    # 避免并发首访同时拉起多个发现进程。发现失败不会写入缓存。
    with _discovery_lock:
        return _cached_tools()


def execute_mcp(name: str, arguments: dict) -> dict:
    return asyncio.run(call_mcp_tool(name, arguments))
