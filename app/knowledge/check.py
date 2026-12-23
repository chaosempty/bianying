import json
from collections import Counter
from pathlib import Path


KB = Path(__file__).resolve().parents[2] / "data" / "knowledge"


def main():
    sources = json.loads((KB / "sources.json").read_text(encoding="utf-8-sig"))
    units = {}
    counts = Counter()
    with (KB / "processed" / "units.jsonl").open(encoding="utf-8") as f:
        for line in f:
            item = json.loads(line)
            uid = item["unit_id"]
            assert uid not in units, f"重复记录 {uid}"
            assert item["text"].strip(), f"空文本 {uid}"
            assert ("page" in item) != ("section" in item), uid
            units[uid] = item
            counts[item["source_id"]] += 1

    assert set(counts) == {s["source_id"] for s in sources}
    print("各来源记录数", dict(counts))

    checks = [
        ("cnn_readme:l33", "uncalibrated"),
        ("d3_readme:l102", "eval.py"),
        ("aigv_paper:p1", "optical flow"),
    ]
    for uid, term in checks:
        item = units[uid]
        text = " ".join(item["text"].split())
        pos = text.casefold().find(term.casefold())
        assert pos >= 0, f"{uid} 未找到 {term}"
        if "page" in item:
            where = f"PDF 第 {item['page']} 页"
        else:
            where = f"{item['section']}，第 {item['line_start']}–{item['line_end']} 行"
        print(item["title"], where)
        print(item["url"])
        print(text[max(0, pos - 40):pos + len(term) + 40])

    print("PASS: Day 17")


if __name__ == "__main__":
    main()
