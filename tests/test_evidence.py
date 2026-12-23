import json
from unittest.mock import Mock

import pytest

from app.agents import knowledge_server
from app.knowledge import evidence


@pytest.fixture
def table(tmp_path, monkeypatch):
    row = dict(source_id="d3_paper", source_version="a"*64, unit_id="d3_paper:p5",
               url="https://example.invalid/paper", page=5, dataset="GenVideo",
               table_no=1, col="mAP", setting="benchmark", gap_pp=28.0,
               left_row="Our D3", left_map=98.46, right_row="AIGVDet [10]", right_map=70.46)
    text = "Our D3 Video 98.46\nAIGVDet [10] Video 70.46\nTable 1. GenVideo"
    units = tmp_path / "units.jsonl"
    units.write_text(json.dumps({**row, "text": text}) + "\n", encoding="utf-8")
    monkeypatch.setattr(evidence, "UNITS", units)
    monkeypatch.setattr(evidence, "collection_name", lambda: "test_collection")

    graph = Mock()
    graph.query.return_value = [{"n": 2}]
    graph.compare.return_value = [row]
    monkeypatch.setattr(knowledge_server, "KnowledgeGraph", lambda: graph)
    db = Mock()
    db.query.return_value = [
        dict(chunk_id=cid, text=text[a:b], char_start=a, char_end=b)
        for cid, a, b in [("last", 25, len(text)), ("first", 0, 14), ("mid", 12, 30)]
    ]
    monkeypatch.setattr(evidence, "MilvusClient", Mock(return_value=db))
    return row, db, graph


def test_graph_to_milvus_joins_overlapping_chunks(table):
    row, db, graph = table
    result = knowledge_server.compare_d3("benchmark")
    assert result["status"] == "ok"
    assert result["row"]["chunk_ids"] == ["first", "mid", "last"]
    for k in ("unit_id", "source_id", "source_version"):
        assert f"{k} == {json.dumps(row[k])}" in db.query.call_args.kwargs["filter"]
    db.close.assert_called_once()
    graph.close.assert_called_once()


@pytest.mark.parametrize("cause", ["gap", "wrong_text", "version", "value", "delta", "missing_collection"])
def test_no_numbers_on_mismatch(table, cause):
    row, db, graph = table
    if cause == "gap":
        db.query.return_value.pop()
    elif cause == "wrong_text":
        db.query.return_value[0]["text"] = "other"
    elif cause == "version":
        row["source_version"] = "b"*64
    elif cause == "value":
        row.update(left_map=98.47, gap_pp=28.01)
    elif cause == "delta":
        row["gap_pp"] = 0
    else:
        db.has_collection.return_value = False
    assert knowledge_server.compare_d3("benchmark") == {"status": "unverified"}
    graph.close.assert_called_once()


def test_local_table_when_milvus_is_down(table):
    _, db, _ = table
    db.query.side_effect = TimeoutError()
    result = knowledge_server.compare_d3("benchmark")
    assert result["status"] == "ok"
    assert result["row"]["chunk_ids"] == []
    db.close.assert_called_once()
