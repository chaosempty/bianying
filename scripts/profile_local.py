"""无云端调用。比较本机 MCP 新会话、复用会话和 E5 模型加载。"""
import asyncio
from time import perf_counter
import json
from app.tools.mcp_adapter import connect_mcp
from app.knowledge.embedding import E5Encoder


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


async def benchmark():
    start = perf_counter()
    async with connect_mcp() as session:
        init_ms = elapsed(start)
        calls = []
        for _ in range(3):
            start = perf_counter()
            result = await session.call_tool("get_score_rule", arguments={"model": "D3"})
            if result.isError or result.structuredContent["direction"] != "lower_more_synthetic":
                raise RuntimeError("规则查询失败")
            calls.append(elapsed(start))
    start = perf_counter()
    encoder = E5Encoder()
    load_ms = elapsed(start)
    encodes = []
    for _ in range(3):
        start = perf_counter()
        encoder.encode(["D3 temporal differences"], query=True)
        encodes.append(elapsed(start))
    return {"mcp_open_ms": init_ms, "rule_ms": calls,
            "e5_open_ms": load_ms, "e5_encode_ms": encodes}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(benchmark())))
