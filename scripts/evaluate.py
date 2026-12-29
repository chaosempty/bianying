"""固定题集。默认仅本地决策，--rag 和 --cloud 分别开启本机向量库与收费 API。"""
import argparse
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from app.core.telemetry import trace
from app.services.memory_items import choose_action

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.json"


def mean(nums):
    return round(sum(nums) / len(nums), 4) if nums else None


def metrics(results, gold):
    # 每道题按页计算 Recall 和倒数排名，未命中记零。
    recall, rr, cited = [], [], []
    for pages, targets in zip(results, gold, strict=True):
        recall.append(len(set(pages) & set(targets)) / len(set(targets)))
        rr.append(next((1/i for i, p in enumerate(pages, 1) if p in targets), 0))
        cited.extend(int(p in targets) for p in pages)
    return dict(recall=mean(recall), mrr=mean(rr), citation_precision=mean(cited),
                hit_rate=mean([r > 0 for r in recall]), pages=results)


def rag(cases, k):
    from app.knowledge.embedding import E5Encoder
    from app.knowledge.vector_store import VectorStore
    from app.knowledge.chunks import UNITS, iter_chunks
    from app.knowledge.ranking import rank_pages, verified_hits
    encoder = E5Encoder()
    chunks = [r for r in iter_chunks(encoder.tokenizer) if r["source_id"] == "d3_paper"]
    with UNITS.open(encoding="utf8") as f:
        pages = {u["unit_id"]: u for u in map(json.loads, f) if u["source_id"] == "d3_paper"}
    results = {method: [] for method in ("dense", "hybrid", "rerank")}
    store = VectorStore(encoder)
    try:
        for query, _ in cases:
            raw = store.search(query, source="d3_paper", k=30)
            dense = verified_hits(raw, pages)
            if not dense:
                raise ValueError("没有可回查的 D3 文献，请检查索引和原文版本")
            for method, hits in rank_pages(query, dense, chunks, k).items():
                checked = verified_hits(hits, pages)
                if len(checked) != len(hits):
                    raise ValueError("引用偏移或版本不符")
                results[method].append([r["page"] for r in hits])
    finally:
        store.client.close()
    return {method: metrics(rows, [c[1] for c in cases]) for method, rows in results.items()}


def decisions(cases):
    rows = []
    for field, value, existing, expected in cases:
        action, _ = choose_action(field, value, [
            {"memory_id": i, "value": v} for i, v in enumerate(existing, 1)
        ])
        rows.append(action == expected)
    return {"cases": len(rows), "action_accuracy": mean(rows)}


def tools(cases):
    from app.agents import assistant
    from app.agents.context_builder import ContextBuilder
    from app.core.context import AgentContext
    from app.services.llm import configured_model, get_model_config
    from app.tools.registry import available_tools, validate_calls
    provider = configured_model()
    config = get_model_config(provider)
    if not config["api_key"].strip():
        raise ValueError("缺少模型密钥")
    tests = []
    for i, (kind, question, expected, args) in enumerate(cases, 1):
        attached = kind in ("image", "video")
        ctx = AgentContext("eval", "eval", uuid4().hex, "sample" if attached else None,
                           is_video=kind == "video")
        schemas = available_tools(kind == "image", video=ctx.is_video, has_jobs=kind == "jobs")
        history, _ = ContextBuilder(question, "", {}, [], []).build(assistant.rules(ctx), tools=schemas)
        start = perf_counter()
        try:
            with trace(ctx.request_id, "eval"):
                _, calls = assistant.respond(provider, history, schemas, lambda *a, **k: None,
                                             require_tool=attached)
                batch = validate_calls(calls, schemas)
            actual = [c["function"]["name"] for c, _ in batch]
            correct = actual == ([expected] if expected else [])
            exact = correct and (not batch or batch[0][1] == args)
            status = ("ok" if exact else "args" if correct else "miss" if not actual
                      else "extra" if not expected else "wrong")
        except Exception as exc:
            status, actual = "error", [type(exc).__name__]
        tests.append(dict(case=i, status=status, actual=actual,
                          ms=round((perf_counter() - start) * 1000)))
    return dict(model=config["model_name"], name_accuracy=mean([r["status"] in ("ok", "args") for r in tests]),
                exact_accuracy=mean([r["status"] == "ok" for r in tests]), cases=tests)


def extraction(cases):
    from app.services.llm import configured_model
    from app.services.memory_extractor import extract_many
    from app.services.proactive_memory import _filter_batch
    from app.services.memory_items import normalize
    provider = configured_model()
    rows = []
    for i, (message, expected) in enumerate(cases, 1):
        with trace(uuid4().hex, "memory"):
            facts = _filter_batch(extract_many(message, provider))
        actual = {(f.field, normalize(f.value)) for f in facts}
        gold = {(field, normalize(value)) for field, value in expected}
        rows.append(dict(case=i, exact=actual == gold, extra=len(actual-gold), missed=len(gold-actual)))
    return {"provider": provider, "exact_accuracy": mean([r["exact"] for r in rows]), "cases": rows}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rag", action="store_true")
    parser.add_argument("--cloud", action="store_true", help="按题各发一次模型请求，不执行工具")
    parser.add_argument("--extract", action="store_true", help="仅用固定合成句子评测云端记忆提取")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = json.loads(CASES.read_text("utf8"))
    report = {"memory": decisions(data["memory"])}
    if args.rag:
        report.update(k=data["k"], rag=rag(data["rag"], data["k"]))
    if args.cloud:
        report.update(tools=tools(data["tools"]))
    if args.extract:
        report.update(extraction=extraction(data["extraction"]))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf8")
    if report["memory"]["action_accuracy"] < 1 or (
        args.cloud and any(c["status"] == "error" for c in report["tools"]["cases"])
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
