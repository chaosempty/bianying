import argparse

from app.knowledge.experiments import load_rows
from app.knowledge.graph import KnowledgeGraph


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "compare"])
    parser.add_argument("--left", default="D3")
    parser.add_argument("--right", default="AIGVDet")
    parser.add_argument("--condition", default="benchmark",
                        choices=["benchmark", "jpeg_q100", "jpeg_q60"])
    args = parser.parse_args()

    graph = KnowledgeGraph()
    try:
        if args.action == "build":
            rows = load_rows()
            print("本次处理记录数", graph.build(rows))
            return

        results = graph.compare(args.left, args.right, args.condition)
        if not results:
            print("当前图谱没有满足这些条件的成对记录，证据不足。")

        for r in results:
            print(f"{r['dataset']} | {r['setting']} | "
                  f"{args.left} {r['left_map']:.2f} vs "
                  f"{args.right} {r['right_map']:.2f} | "
                  f"差值 {r['gap_pp']:+.2f} 个百分点")
            print(f"{r['unit_id']} 表 {r['table_no']}，"
                  f"行 {r['left_row']} / {r['right_row']}，列 {r['col']}")
            print(f"{r['url']}#page={r['page']}")
    finally:
        graph.close()


if __name__ == "__main__":
    main()
