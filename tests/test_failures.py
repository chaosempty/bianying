import json
from unittest.mock import Mock

import httpx
import pytest
from openai import APIConnectionError
from redis.exceptions import ConnectionError as RedisConnectionError

from app.agents import research
from app.core import request_audit
from app.core.config import settings
from app.routers import conversations as routes
from app.services import conversations, video_jobs as jobs
from app.services.short_memory import memory


def packets(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        json.loads(line[6:]) for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def test_interrupted_worker_and_retry_limit(client, login):
    login("worker23")
    # 这里只测队列，不解码视频。文件只会写入 tmp_path。
    res = client.post("/detect/video", files={"file": ("demo.mp4", b"fixture", "video/mp4")})
    assert res.status_code == 202
    job_id = res.json()["job_id"]
    path = "/detect/video/jobs/" + job_id
    assert client.get(path).json()["attempts"] == 0

    for attempt in range(1, jobs.MAX_ATTEMPTS + 1):
        job = jobs.claim_video_job()
        assert job["job_id"] == job_id
        assert jobs.claim_video_job() is None
        assert client.post(path + "/retry").status_code == 409
        if attempt == 1:
            # 模拟 Worker 刚领取就退出，下一次启动执行恢复函数。
            jobs.recover_interrupted_jobs()
        else:
            jobs.finish_video_job(job_id, error="模拟解码失败")

        failed = client.get(path).json()
        assert failed["status"] == "failed"
        assert failed["attempts"] == attempt
        retry = client.post(path + "/retry")
        if attempt < jobs.MAX_ATTEMPTS:
            assert retry.status_code == 202
            assert client.get(path).json()["status"] == "queued"
        else:
            assert retry.status_code == 409
            assert jobs.claim_video_job() is None


def test_other_account_cannot_start_graph(client, chat, login, monkeypatch):
    _, _, path = chat
    graph = Mock()
    monkeypatch.setattr(routes, "workflow", graph)
    login("other23")
    response = client.post(path + "/chat/stream", json={
        "content": "查看报告", "research_condition": "benchmark",
    })
    assert response.status_code == 404
    graph.stream.assert_not_called()
    assert "x-request-id" in response.headers


def test_memory_recovers_after_outage(chat, monkeypatch):
    uid, cid, _ = chat
    monkeypatch.setattr(settings, "REDIS_ENABLED", True)
    monkeypatch.setattr(settings, "HISTORY_MESSAGE_LIMIT", 6)
    cache = Mock()
    monkeypatch.setattr(memory, "client", cache)
    last = conversations.save_turn(cid, uid, "第一问", "第一答", 0)
    assert last is not None

    cache.get.side_effect = RedisConnectionError("模拟不可用")
    offline = conversations.get_chat_context(cid, uid)
    assert offline["memory_source"] == "offline"
    assert [m["content"] for m in offline["messages"]] == ["第一问", "第一答"]
    cache.set.assert_not_called()

    # Redis 恢复，但仍有一份旧缓存。SQLite 的最新消息编号优先。
    cache.get.side_effect = None
    cache.get.return_value = json.dumps({"last_id": 0, "limit": 6, "messages": []})
    stale = conversations.get_chat_context(cid, uid)
    assert stale["memory_source"] == "stale"
    cache.set.assert_called_once()
    key, payload = cache.set.call_args.args
    assert key == memory.cache_key(uid, cid)
    assert json.loads(payload)["last_id"] == last

    cache.get.return_value = payload
    hit = conversations.get_chat_context(cid, uid)
    assert hit["memory_source"] == "hit"
    assert hit["messages"] == offline["messages"]


def test_stream_failure_has_no_partial_history(client, chat, monkeypatch):
    _, _, path = chat
    logs = []
    monkeypatch.setattr(request_audit.log, "info", logs.append)

    def fail_midway(*args):
        yield "只生成了一半"
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))

    monkeypatch.setattr(routes, "stream_text", fail_midway)
    res = client.post(path + "/chat/stream", json={"content": "私密测试内容"})
    events = packets(res)
    assert any(e["type"] == "delta" for e in events)
    assert events[-1]["type"] == "error"
    assert all(e["type"] != "done" for e in events)
    entry = json.loads(logs[-1])
    assert entry["request_id"] == res.headers["x-request-id"]
    assert entry["route"] == "/conversations/{conversation_id}/chat/stream"
    assert entry["status"] == 200 and entry["stream_result"] == "error"
    assert entry["body_complete"] and entry["elapsed_ms"] >= 0
    assert "私密测试内容" not in logs[-1] and "只生成了一半" not in logs[-1]
    assert path.split("/")[-1] not in logs[-1]
    assert client.get(path).json()["messages"] == []


@pytest.mark.parametrize("missing", ["compare_d3", "search_d3", "both"])
def test_research_degrades(client, chat, monkeypatch, missing):
    _, _, path = chat
    graph_down = missing in {"compare_d3", "both"}
    vector_down = missing in {"search_d3", "both"}

    async def retrieve(condition):
        assert condition == "benchmark"
        table = {
            "url": "https://example.invalid/paper.pdf", "page": 5,
            "table_no": 1, "left_map": 98.46, "right_map": 70.46, "gap_pp": 28.0,
        }
        passage = {"chunk_id": "demo1", "page": 1, "text": "测试片段", "url": table["url"]}
        return {
            "compare_d3": {"status": "unavailable"} if graph_down
                          else {"status": "ok", "row": table},
            "search_d3": {"status": "unavailable"} if vector_down
                         else {"status": "ok", "hits": [passage]},
        }

    fake_model = Mock(return_value={
        "model": "mock", "answer": "片段 demo1 提及方法", "total_tokens": 0,
    })
    monkeypatch.setattr(research, "retrieve", retrieve)
    monkeypatch.setattr(research, "generate", fake_model)
    res = client.post(path + "/chat/stream", json={
        "content": "请对照论文", "research_condition": "benchmark",
    })
    events = packets(res)
    assert events[-1]["type"] == "done"
    tools = next(e["tools"] for e in events if "tools" in e)
    assert tools["compare_d3"] == ("unavailable" if graph_down else "ok")
    assert tools["search_d3"] == ("unavailable" if vector_down else "ok")
    messages = client.get(path).json()["messages"]
    assert len(messages) == 2
    answer = messages[-1]["content"]
    assert answer == "".join(e["text"] for e in events if e["type"] == "delta")
    assert ("28.00" in answer) == (not graph_down)
    assert ("无法给出差值" in answer) == graph_down
    assert ("文献检索暂不可用" in answer) == vector_down
    expected = ([] if graph_down else ["table"]) + ([] if vector_down else ["passage"])
    assert [s["kind"] for s in messages[-1]["sources"]] == expected
    assert messages[-1]["sources"] == events[-1]["sources"]
    # 空会话没有 D3 报告，只有查到片段时才需要文献助手生成文字。
    assert fake_model.call_count == (0 if vector_down else 1)
