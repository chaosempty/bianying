from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from app.knowledge.graph import KnowledgeGraph
from app.services.report_review import RULES

server = FastMCP("bianying-knowledge")


@server.tool()
def compare_d3(condition: Literal["benchmark", "jpeg_q60", "jpeg_q100"]) -> dict[str, Any]:
    """在 GenVideo 上比较 D3 和 AIGVDet 的同条件 mAP。"""
    # 发现工具和查分数规则时不加载向量库或编码器。
    from app.knowledge.evidence import EvidenceMismatch, verify_table

    graph = KnowledgeGraph()
    try:
        count = graph.query("MATCH (e:BYExperiment) RETURN count(e) AS n")[0]["n"]
        if not count:
            return {"status": "not_ready"}
        rows = [r for r in graph.compare("D3", "AIGVDet", condition)
                if r["dataset"] == "GenVideo"]
        if not rows:
            return {"status": "no_pair"}
        if len(rows) != 1:
            return {"status": "unverified"}
        row = rows[0]
        try:
            proof = verify_table(row)
        except EvidenceMismatch:
            return {"status": "unverified"}
        row["chunk_ids"] = list(dict.fromkeys(
            cid for item in (proof or []) for cid in item["chunk_ids"]
        ))
        return {"status": "ok", "row": row}
    finally:
        graph.close()


@server.tool()
def search_d3(query: str) -> dict[str, Any]:
    """在 D3 论文中找方法背景，最多返回三个不同页面的片段。"""
    from app.knowledge.embedding import E5Encoder
    from app.knowledge.vector_store import VectorStore
    from app.core.config import settings
    from app.knowledge.chunks import UNITS, iter_chunks
    from app.knowledge.ranking import rank_pages, verified_hits
    import json

    if not 1 <= len(query.strip()) <= 180:
        raise ValueError("检索词长度应在 1 到 180 之间")
    store = VectorStore(E5Encoder())
    try:
        if not store.client.has_collection(store.name):
            return {"status": "not_ready", "hits": []}
        mode = settings.D3_RANKING
        rows = store.search(query, source="d3_paper", k=30)
        with UNITS.open(encoding="utf8") as f:
            pages = {u["unit_id"]: u for u in map(json.loads, f) if u["source_id"] == "d3_paper"}
        rows = verified_hits(rows, pages)
        if mode != "dense":
            chunks = [r for r in iter_chunks(store.encoder.tokenizer) if r["source_id"] == "d3_paper"]
            rows = verified_hits(rank_pages(query, rows, chunks)[mode], pages)
        rows = rows[:3]
        keys = ("unit_id", "source_version", "chunk_id", "page", "url", "text")
        hits = [{k: r[k] for k in keys} for r in rows]
        return {"status": "ok" if hits else "empty", "hits": hits}
    finally:
        store.client.close()


@server.tool()
def get_score_rule(
    model: Literal[
        "CNNDetection",
        "UniversalFakeDetect",
        "D3",
        "AIGVDet"
    ]
) -> dict[str, Any]:
    """查询指定检测器的分数方向和参考分界。threshold 为 null 表示没有适用阈值。"""

    media_type, score_field, direction, threshold = RULES[model]

    return {
        "status": "ok",
        "model": model,
        "media_type": media_type,
        "score_field": score_field,
        "direction": direction,
        "threshold": threshold,
    }


if __name__ == "__main__":
    server.run(transport="stdio")
