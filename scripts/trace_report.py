"""汇总启动器的 JSON 日志，只输出指标，不回显输入的原始行。"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re


def total(rows, key):
    values = [r.get(key) for r in rows]
    if any(v is None for v in values):
        return None
    return round(sum(values), 10)


def summarize(lines, request_id=None):
    groups = defaultdict(list)
    tools = defaultdict(list)
    http = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not re.fullmatch("[0-9a-f]{32}", str(row.get("request_id"))):
            continue
        if request_id and row["request_id"] != request_id:
            continue
        if row.get("event") == "llm":
            groups[row["phase"]].append(row)
        elif row.get("event") in ("tool", "detector"):
            tools[row["name"]].append(row)
        elif row.get("stream_result"):
            http.append(row)

    return {
        "streams": len(http), "committed": sum(r["stream_result"] == "done" for r in http),
        "usage": {name: {"calls": len(rows), "errors": sum(r.get("status") == "error" for r in rows), **{
            k: total(rows, k) for k in ("input_tokens", "output_tokens", "total_tokens", "estimated_cny")
        }} for name, rows in groups.items()},
        "operations": {name: {"count": len(rows),
                              "errors": sum(r["status"] in ("failed", "error") for r in rows),
                              "mean_ms": round(total(rows, "elapsed_ms") / len(rows), 2)}
                       for name, rows in tools.items()},
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("log", type=Path)
    cli.add_argument("--request-id")
    args = cli.parse_args()
    with args.log.open(encoding="utf-8-sig", errors="replace") as f:
        print(json.dumps(summarize(f, args.request_id), indent=2))
