import json
import re

from pymilvus import MilvusClient

from app.knowledge.chunks import collection_name, iter_chunks


class VectorStore:
    def __init__(self, encoder):
        self.encoder = encoder
        self.name = collection_name()
        self.client = MilvusClient(uri="http://127.0.0.1:19538", timeout=10)

    def build(self):
        db = self.client
        if not db.has_collection(self.name):
            db.create_collection(
                collection_name=self.name,
                dimension=384,
                primary_field_name="chunk_id",
                id_type="string",
                max_length=256,
                auto_id=False,
                metric_type="COSINE",
                enable_dynamic_field=True,
                consistency_level="Strong",
            )
        db.load_collection(self.name)
        rows = list(iter_chunks(self.encoder.tokenizer))
        if not rows or len({r["chunk_id"] for r in rows}) != len(rows):
            raise ValueError("未生成片段，或片段编号重复")

        for i in range(0, len(rows), 8):
            batch = rows[i:i + 8]
            texts = [
                r["model"] + " | " + r.get("section", "") + "\n" + r["text"]
                for r in batch
            ]
            vectors = self.encoder.encode(texts)
            for row, vector in zip(batch, vectors):
                row["vector"] = vector.tolist()
            db.upsert(collection_name=self.name, data=batch)
            if i % 80 == 0:
                print("已写入", i + len(batch), "/", len(rows))

        db.flush(self.name)
        count = db.query(
            collection_name=self.name,
            filter="",
            output_fields=["count(*)"],
            consistency_level="Strong",
        )[0]["count(*)"]
        if count != len(rows):
            raise RuntimeError(f"预计 {len(rows)} 条，实际 {count} 条")
        print(self.name, "片段数", count)

    def search(self, query: str, source: str = "", k: int = 5):
        if not query.strip():
            raise ValueError("问题不能为空")
        if source and not re.fullmatch(r"[a-z0-9_]+", source):
            raise ValueError("source 应填写清单中的 source_id")
        if not self.client.has_collection(self.name):
            raise ValueError("请先执行 build")
        self.client.load_collection(self.name)

        vector = self.encoder.encode([query], query=True)[0]
        expr = "source_id == " + json.dumps(source) if source else ""
        hits = self.client.search(
            collection_name=self.name,
            data=[vector.tolist()],
            filter=expr,
            limit=30,
            output_fields=[
                "unit_id", "title", "url", "path", "text", "source_id",
                "source_version", "page", "section", "line_start",
                "line_end", "char_start", "char_end",
            ],
            search_params={"metric_type": "COSINE", "params": {}},
        )[0]

        seen = set()
        results = []
        for hit in hits:
            row = hit["entity"]
            if row["unit_id"] in seen:
                continue
            seen.add(row["unit_id"])
            results.append({
                **row, "chunk_id": hit["chunk_id"], "score": hit["distance"],
            })
            if len(results) == k:
                break
        return results
