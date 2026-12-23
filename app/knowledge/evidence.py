"""核对 D3 论文 GenVideo 表 1 的两行数据，不能跨版本拼接。"""
import json

from pymilvus import MilvusClient
from pymilvus.exceptions import MilvusException

from app.knowledge.chunks import UNITS, collection_name


class EvidenceMismatch(ValueError):
    """已有资料不能支持图谱中的实验记录。"""


def table_rows(row):
    with UNITS.open(encoding="utf-8") as f:
        page = next((u for u in map(json.loads, f)
                     if u["unit_id"] == row["unit_id"]), None)
    if not page or any(page[k] != row[k] for k in
                       ("source_id", "source_version", "page", "url")):
        raise EvidenceMismatch("原文版本或位置不符")

    text = page["text"]
    table, caption, rest = text.partition("Table 1.")
    if (not caption or "GenVideo" not in rest[:100]
            or row["dataset"] != "GenVideo" or row["setting"] != "benchmark"
            or row["source_id"] != "d3_paper" or row["table_no"] != 1
            or row["col"] != "mAP" or row["left_row"] != "Our D3"
            or row["right_row"] != "AIGVDet [10]"
            or round(row["left_map"] - row["right_map"], 2) != row["gap_pp"]):
        raise EvidenceMismatch("实验、表格或差值不符")

    lines = []
    for side in ("left", "right"):
        label, value = row[side + "_row"], row[side + "_map"]
        matches = [line.rstrip() for line in table.splitlines()
                   if line.startswith(label + " ") and line.rstrip().endswith(f" {value:.2f}")]
        if len(matches) != 1:
            raise EvidenceMismatch(f"无法唯一核对 {label} 的 mAP")
        lines.append(matches[0])
    return text, lines


def match_chunks(text, lines, parts):
    """用原文偏移量核对完整行。相邻片段允许重叠，不能留空隙。"""
    ordered = sorted(parts, key=lambda part: part["char_start"])
    proof = []
    for line in lines:
        start = text.index(line)
        end = start + len(line)
        cursor = start
        ids = []
        for part in ordered:
            a, b = part["char_start"], part["char_end"]
            if 0 <= a <= cursor < b <= len(text) and part["text"] == text[a:b]:
                cursor = b
                ids.append(part["chunk_id"])
                if cursor >= end:
                    break
        if cursor < end:
            raise EvidenceMismatch("Milvus 片段不足以覆盖两行原文")
        proof.append({"line": line, "chunk_ids": ids})
    return proof


def verify_table(row):
    text, lines = table_rows(row)
    expr = " and ".join(k + " == " + json.dumps(row[k])
                        for k in ("source_id", "unit_id", "source_version"))
    # 图谱和本地表格能独立核对。向量服务掉线时标明降级，不能声称已命中片段。
    try:
        db = MilvusClient(uri="http://127.0.0.1:19538", timeout=4)
        try:
            name = collection_name()
            if not db.has_collection(name):
                raise EvidenceMismatch("找不到当前版本的向量集合")
            db.load_collection(name, timeout=6)
            parts = db.query(collection_name=name, filter=expr, timeout=5,
                             output_fields=["chunk_id", "text", "char_start", "char_end"])
        finally:
            db.close()
    except (MilvusException, OSError, TimeoutError):
        return None
    return match_chunks(text, lines, parts)
