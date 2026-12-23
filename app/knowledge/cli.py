import argparse

from app.knowledge.embedding import E5Encoder
from app.knowledge.vector_store import VectorStore


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "search"])
    parser.add_argument("question", nargs="?", default="")
    parser.add_argument("--source", default="")
    args = parser.parse_args()

    store = VectorStore(E5Encoder())
    try:
        if args.action == "build":
            store.build()
            return

        results = store.search(args.question, args.source)
        if not results:
            print("没有匹配记录，请检查来源编号或资料是否已入库")
        for rank, row in enumerate(results, 1):
            if row.get("page") is not None:
                where = f"PDF 第 {row['page']} 页"
            else:
                where = f"{row['section']} 第 {row['line_start']}–{row['line_end']} 行"
            print(f"\n[{rank}] {row['score']:.4f}  {row['chunk_id']}")
            print(row["title"], where)
            print(row["url"])
            print(" ".join(row["text"].split())[:320])
    finally:
        store.client.close()


if __name__ == "__main__":
    main()
