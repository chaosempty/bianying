"""Milvus 只保存向量和定位字段。调用方必须回读 SQLite 校验命中。"""
import json
import logging
import socket
from contextlib import contextmanager
from functools import lru_cache
from threading import Lock

from app.core.config import settings

COLLECTION = "bianying_memory_e5_v1"
log = logging.getLogger(__name__)
_init_lock = Lock()


@lru_cache(maxsize=1)
def _encoder():
    from app.knowledge.embedding import E5Encoder
    return E5Encoder()


@contextmanager
def connection():
    # 轻量启动时避免 gRPC 的长时间重试，也不加载 E5 权重。
    with socket.create_connection(("127.0.0.1", 19538), timeout=0.3):
        pass
    from pymilvus import MilvusClient
    client = MilvusClient(uri="http://127.0.0.1:19538", timeout=3)
    try:
        yield client
    finally:
        client.close()


def key(owner, mid):
    return f"{owner}:{mid}"


def purge(owner, memory_id):
    if not settings.MEMORY_VECTOR_ENABLED:
        return
    try:
        with connection() as db:
            if db.has_collection(COLLECTION, timeout=3):
                db.delete(COLLECTION, ids=[key(owner, memory_id)], timeout=3)
    except Exception as exc:
        log.info("记忆索引删除延迟至下次同步 %s", type(exc).__name__)


def search(owner, rows, question):
    expr = "owner == " + json.dumps(owner)
    fields = ["owner", "memory_id", "version"]
    with connection() as db:
        with _init_lock:
            if not db.has_collection(COLLECTION, timeout=3):
                if not rows:
                    return []
                db.create_collection(
                    collection_name=COLLECTION, dimension=384, primary_field_name="pk",
                    id_type="string", max_length=128, auto_id=False, metric_type="COSINE",
                    enable_dynamic_field=True, consistency_level="Strong", timeout=10,
                )
            encoder = _encoder() if rows else None
        cached = db.query(COLLECTION, filter=expr, output_fields=fields,
                          consistency_level="Strong", timeout=4)
        versions = {r["memory_id"]: r["version"] for r in cached if r["owner"] == owner}
        stale = versions.keys() - {r["memory_id"] for r in rows}
        if stale:
            db.delete(COLLECTION, ids=[key(owner, mid) for mid in stale], timeout=4)
        if not rows:
            return []
        changed = [r for r in rows if versions.get(r["memory_id"]) != r["version"]]
        for start in range(0, len(changed), 8):
            batch = changed[start:start + 8]
            vectors = encoder.encode([r["value"] for r in batch])
            db.upsert(COLLECTION, data=[{
                "pk": key(owner, r["memory_id"]), "owner": owner,
                "memory_id": r["memory_id"], "version": r["version"],
                "vector": vector.tolist(),
            } for r, vector in zip(batch, vectors)], timeout=5)
        query = encoder.encode([question[:160]], query=True)[0]
        hits = db.search(
            COLLECTION, data=[query.tolist()], filter=expr, limit=3,
            output_fields=fields, consistency_level="Strong", timeout=4,
        )[0]
        return [h["entity"] for h in hits]


def recall(memory, owner, question):
    if not settings.MEMORY_VECTOR_ENABLED:
        return memory.list_items(owner, limit=10)
    rows = memory.list_items(owner)
    if not rows and not memory.needs_cleanup(owner):
        return []
    try:
        hits = search(owner, rows, question)
        if not rows:
            memory.finish_cleanup(owner)
            return []
        # 在查询期间用户可能编辑或删除了这条记忆，向量不具有读权限。
        current = {(r["memory_id"], r["version"]): r for r in memory.list_items(owner)}
        selected = {}
        for hit in hits:
            item = current.get((hit["memory_id"], hit["version"]))
            if hit["owner"] == owner and item:
                selected[item["memory_id"]] = item
        return list(selected.values())
    except Exception as exc:
        log.info("记忆检索回退到 SQLite %s", type(exc).__name__)
        return memory.list_items(owner, limit=10)
