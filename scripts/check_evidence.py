"""python -m scripts.check_evidence   仅访问本机图谱、向量库和原文。"""
from neo4j.exceptions import AuthError, ServiceUnavailable

from app.knowledge.evidence import EvidenceMismatch, verify_table
from app.knowledge.graph import KnowledgeGraph


def main():
    graph = KnowledgeGraph()
    try:
        rows = [r for r in graph.compare("D3", "AIGVDet", "benchmark")
                if r["dataset"] == "GenVideo"]
    finally:
        graph.close()
    if len(rows) != 1:
        raise EvidenceMismatch("图谱没有唯一的 GenVideo 基准对照")
    row = rows[0]
    proof = verify_table(row)
    if not proof:
        raise EvidenceMismatch("Milvus 暂不可用，未完成跨库核验")
    for item in proof:
        print(", ".join(item["chunk_ids"]), item["line"])
    print(f"GenVideo 基准，D3 减 AIGVDet 为 {row['gap_pp']:+.2f} 个百分点")
    print(f"{row['url']}#page={row['page']} 表 {row['table_no']}")


if __name__ == "__main__":
    try:
        main()
    except EvidenceMismatch as exc:
        raise SystemExit(str(exc)) from None
    except AuthError:
        raise SystemExit("Neo4j 鉴权失败，请检查原数据卷与 neo4j.env 是否配套") from None
    except ServiceUnavailable:
        raise SystemExit("Neo4j 暂不可用，请检查 docker compose ps 并等待服务就绪") from None
    except FileNotFoundError:
        raise SystemExit("缺少本地资料或配置，请检查 docs/setup.md") from None
