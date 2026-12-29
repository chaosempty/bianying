import asyncio
import logging
import sys
from pathlib import Path
from typing import Literal

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from app.core.telemetry import span

Condition = Literal["benchmark", "jpeg_q60", "jpeg_q100"]
log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]


async def retrieve(condition: Condition) -> dict:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-B", "-m", "app.agents.knowledge_server"],
        cwd=str(ROOT),
    )
    topic = "D3 video detection second-order features temporal differences"
    if condition != "benchmark":
        topic += " JPEG compression robustness " + condition

    calls = {
        "compare_d3": {"condition": condition},
        "search_d3": {"query": topic},
    }
    evidence = {name: {"status": "unavailable"} for name in calls}
    try:
        async with asyncio.timeout(60):
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    names = {tool.name for tool in tools.tools}
                    for name, args in calls.items():
                        if name not in names:
                            continue
                        try:
                            with span("tool", name):
                                async with asyncio.timeout(25):
                                    result = await session.call_tool(name, arguments=args)
                                if result.isError:
                                    raise RuntimeError("知识工具执行失败")
                            obj = result.structuredContent
                            if not result.isError and isinstance(obj, dict) and "status" in obj:
                                evidence[name] = obj
                            else:
                                log.warning("%s 没有返回有效数据", name)
                        except Exception as exc:
                            log.warning("%s 失败 %s", name, type(exc).__name__)
    except Exception as exc:
        log.warning("MCP 会话中断 %s", type(exc).__name__)
    return evidence


if __name__ == "__main__":
    condition = sys.argv[1] if len(sys.argv) > 1 else "benchmark"
    data = asyncio.run(retrieve(condition))
    print("图谱", data["compare_d3"])
    papers = data["search_d3"]
    print("文献", papers["status"])
    for h in papers.get("hits", []):
        print(h["chunk_id"], h["text"][:100])
