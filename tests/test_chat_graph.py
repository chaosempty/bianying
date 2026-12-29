"""主图使用真实 LangGraph、SQLite 和流式 HTTP，替换云端及工具进程。"""
import json
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.agents import assistant, chat_graph, research
from app.agents.context_builder import ContextBuilder, estimate_tokens
from app.core.config import settings
from app.services import conversations


def tool(name):
    return {"type": "function", "function": {
        "name": name, "parameters": {"type": "object", "additionalProperties": False},
    }}


def invoke(client, path, text):
    response = client.post(path + "/chat/assistant", data={"content": text})
    response.raise_for_status()
    packets = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not chat_graph.checkpoints.get_tuple(
        {"configurable": {"thread_id": response.headers["x-request-id"]}}
    )
    return packets


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(settings, "LLM_MAX_TOKENS", 512)
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_BUDGET", 8192)
    monkeypatch.setattr(settings, "AGENT_MAX_TOOL_ROUNDS", 2)
    monkeypatch.setattr(chat_graph, "available_tools", lambda *a, **k: [
        tool("read_reports"), tool("compare_reports"), tool("video_status"),
    ])
    media = Mock(side_effect=lambda ctx, batch, pending: {
        call["id"]: {"status": "ok", "result": call["function"]["name"]} for call, _ in batch
    })
    monkeypatch.setattr(assistant.media_client, "run_media", media)
    return media


def script(monkeypatch, *steps):
    seen = []

    def stream(model, messages, *, tools):
        seen.append((messages, tools))
        step = steps[len(seen) - 1]
        if not step:
            yield "回"
            yield "答"
            return []
        return [{"type": "function", "id": str(len(seen)),
                 "function": {"name": step, "arguments": "{}"}}]

    monkeypatch.setattr(assistant, "stream_text", stream)
    return seen


def test_loop_checkpoint_and_one_commit(client, chat, calls, monkeypatch):
    seen = script(monkeypatch, "read_reports", "compare_reports", None)
    save = Mock(wraps=conversations.save_turn)
    monkeypatch.setattr(conversations, "save_turn", save)
    checkpoint = Mock(wraps=chat_graph.checkpoints.put)
    monkeypatch.setattr(chat_graph.checkpoints, "put", checkpoint)
    packets = invoke(client, chat[2], "先读报告再比较")
    assert packets[-1]["type"] == "done", packets
    assert checkpoint.call_count >= 5
    assert calls.call_count == 2 and len(seen) == 3
    assert seen[2][1] is None
    assert [m["role"] for m in seen[2][0][-4:]] == ["assistant", "tool"] * 2
    assert [m["tool_call_id"] for m in seen[2][0] if m["role"] == "tool"] == ["1", "2"]
    assert packets[-1]["agent"]["rounds"] == 2
    assert len(packets[-1]["agent"]["budgets"]) == 3
    save.assert_called_once()
    assert [m["content"] for m in client.get(chat[2]).json()["messages"]] == ["先读报告再比较", "回答"]


def test_limit_no_partial_save(client, chat, calls, monkeypatch):
    monkeypatch.setattr(settings, "AGENT_MAX_TOOL_ROUNDS", 1)
    seen = script(monkeypatch, "read_reports", "compare_reports")
    packets = invoke(client, chat[2], "需要更多证据")
    assert seen[1][1] is None and calls.call_count == 1
    assert packets[-1] == {"type": "error", "text": "工具调用超出允许范围"}
    assert not client.get(chat[2]).json()["messages"]


def test_long_chat_and_summary(client, chat, calls, monkeypatch):
    uid, cid, path = chat
    monkeypatch.setattr(settings, "HISTORY_MESSAGE_LIMIT", 6)
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_BUDGET", 2700)
    last = 0
    for i in range(5):
        last = conversations.save_turn(cid, uid, f"第{i}问", "旧答案" * 700, last)
    assert not conversations.earlier_messages(cid, "other", last, 6)
    seen = script(monkeypatch, None)
    question = "保留我的当前问题和确认信息"
    packets = invoke(client, path, question)
    assert packets[-1]["type"] == "done", packets
    metrics = packets[-1]["agent"]
    assert metrics["rounds"] == 0 and not calls.called and len(seen) == 1
    budget = metrics["budgets"][0]
    assert budget["before"] > budget["limit"] >= budget["input"]
    messages, tools = seen[0]
    assert estimate_tokens(messages, tools) == budget["input"]
    payload = json.loads(messages[-1]["content"])
    assert payload["question"] == question and "第1问" in payload["history_summary"]
    assert "旧答案" not in str(messages)
    assert all(private not in str(messages) for private in (uid, cid))
    assert len(client.get(path).json()["messages"]) == 12


def test_mandatory_overflow_fails_closed(client, chat, calls, monkeypatch):
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_BUDGET", 1100)
    seen = script(monkeypatch, None)
    result = invoke(client, chat[2], "很长的问题" * 190)
    assert result[-1]["type"] == "error" and "预算" in result[-1]["text"]
    assert not seen and not calls.called
    assert not client.get(chat[2]).json()["messages"]
    context = ContextBuilder("问题", "", {}, [], [])
    with pytest.raises(HTTPException):
        context.build(tail=[{"role": "tool", "content": "结果" * 2000}])


def test_research_drops_unseen_sources(monkeypatch):
    monkeypatch.setattr(settings, "CONTEXT_TOKEN_BUDGET", 1800)
    monkeypatch.setattr(settings, "LLM_MAX_TOKENS", 512)
    state = {
        "model": "qwen", "question": "查 D3 实验", "condition": "benchmark",
        "personal": {"answer": "没有报告", "total_tokens": 0},
        "evidence": {"compare_d3": {"status": "no_pair"}, "search_d3": {
            "status": "ok", "hits": [{"chunk_id": "a", "text": "第一段"},
                                     {"chunk_id": "b", "text": "超长" * 1500}],
        }},
    }
    reply = Mock(return_value={"answer": "方法", "total_tokens": 1})
    monkeypatch.setattr(research, "generate", reply)
    state.update(research.paper_agent(state))
    prompt = reply.call_args.args[1][-1]["content"]
    assert "第一段" in prompt and "超长" not in prompt and state["question"] in prompt
    assert [s["chunk_id"] for s in research.merge(state)["result"]["sources"]] == ["a"]
