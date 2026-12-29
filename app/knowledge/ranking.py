"""D3 英文论文的小规模对照实验。向量、BM25 融合、短语重排共用页级去重。"""
from collections import Counter
from math import log
import re
import unicodedata


def tokens(text):
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", text).casefold())


def rank_pages(query, dense, chunks, k=3):
    # 词法召回覆盖全文，包括向量检索没有召回的页面。
    terms = tokens(query)
    docs = [tokens(c["text"]) for c in chunks]
    if not docs or not query.strip() or k < 1:
        raise ValueError("缺少文献、检索词或 K")
    # 英文论文遇到纯中文问题时，词法分支没有证据，按向量顺序返回。
    avg = sum(map(len, docs)) / len(docs) or 1
    df = Counter(t for doc in docs for t in set(doc))
    weights = {t: log(1 + (len(docs) - df[t] + .5) / (df[t] + .5)) for t in terms}

    def score(doc):
        counts = Counter(doc)
        norm = 1.2 * (.25 + .75 * len(doc) / avg)
        return sum(w * counts[t] * 2.2 / (counts[t] + norm) for t, w in weights.items())

    def unique(rows):
        seen = set()
        for row in rows:
            if row["page"] not in seen:
                seen.add(row["page"])
                yield row

    lexical = [(score(d), c) for d, c in zip(docs, chunks)]
    sparse = list(unique(c for s, c in sorted(lexical, key=lambda x: -x[0]) if s > 0))
    dense = list(unique(dense))
    scores = Counter()
    best = {}
    for rows in (dense, sparse):
        for rank, row in enumerate(rows, 1):
            scores[row["page"]] += 1 / (60 + rank)
            best[row["page"]] = row
    fused = [best[p] for p, _ in scores.most_common()]
    pairs = set(zip(terms, terms[1:]))

    def rerank(row):
        doc = tokens(row["text"])
        overlap = len(pairs & set(zip(doc, doc[1:]))) / max(1, len(pairs))
        return scores[row["page"]] + .02 * overlap

    return {"dense": dense[:k], "hybrid": fused[:k],
            "rerank": sorted(fused, key=rerank, reverse=True)[:k]}


def verified_hits(rows, pages):
    """只允许与本地同版本原文、偏移量和链接一致的 D3 片段。"""
    verified = []
    for r in rows:
        page = pages.get(r["unit_id"])
        if not page or page["source_id"] != "d3_paper":
            continue
        if any(r[k] != page[k] for k in ("source_version", "page", "url")):
            continue
        left, right = r["char_start"], r["char_end"]
        if 0 <= left < right <= len(page["text"]) and page["text"][left:right] == r["text"]:
            verified.append(r)
    return verified
