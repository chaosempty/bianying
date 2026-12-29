import json

import pytest

from app.routers import conversations as chats
from app.services import memory_extractor, proactive_memory

BASE = "/me/memories"
MODE = BASE + "/proactive"
GOAL = "准备 AI Agent 面试"
OTHER = "学习视频取证"


def state(client):
    return client.get(MODE).raise_for_status().json()


def switch(client, mode):
    return client.put(MODE, json={"mode": mode}).raise_for_status().json()


def decide(client, item, accept):
    return client.post(f"{BASE}/suggestions/{item['id']}", json={"accept": accept})


@pytest.fixture
def ask(client, chat, monkeypatch):
    prompts = []
    extractions = []

    def answer(model, messages, **kwargs):
        prompts.append(messages)
        return {"answer": "模拟回复"}

    def extract(model, messages):
        text = messages[-1]["content"]
        extractions.append((model, text, len(messages)))
        candidate = {"field": "goal", "value": text.removeprefix("我")}
        return {"answer": json.dumps({"candidates": [candidate]})}

    monkeypatch.setattr(chats, "generate", answer)
    monkeypatch.setattr(chats, "stream_text", lambda *args: iter([answer(*args)["answer"]]))
    monkeypatch.setattr(memory_extractor, "generate", extract)

    def send(text="我" + GOAL, stream=False):
        path = chat[2] + ("/chat/stream" if stream else "/chat")
        return client.post(path, json={"content": text, "model": "deepseek"}).raise_for_status()

    send.prompts = prompts
    send.extractions = extractions
    return send


@pytest.mark.parametrize("stream", [True, False])
def test_review_after_success_only(client, ask, stream):
    assert state(client) == {"mode": "off", "processing": False, "suggestions": [], "items": [], "profile": {}}
    ask(stream=stream)
    assert not ask.extractions
    switch(client, "review")
    response = ask(stream=stream)
    assert '"memory_pending":true' in response.text.replace(" ", "")
    assert ask.extractions == [("deepseek", "我" + GOAL, 2)]
    first, = state(client)["suggestions"]
    assert first["value"] == GOAL and not state(client)["processing"]
    assert client.get(BASE).json() == {}
    ask("我准备ai agent面试。")
    assert state(client)["suggestions"] == [first]
    assert ask.prompts[-1][-1]["content"] == "我准备ai agent面试。"
    assert decide(client, first, False).json()["suggestions"] == []
    assert client.get(BASE).json() == {}
    ask()
    item, = state(client)["suggestions"]
    assert decide(client, first, True).status_code == 404
    assert decide(client, item, True).json()["profile"] == {"goal": GOAL}
    ask("举例")
    assert json.loads(ask.prompts[-1][-1]["content"])["profile"] == {"goal": GOAL}


def test_auto_never_replaces_existing(client, ask):
    switch(client, "auto")
    ask()
    assert state(client)["profile"] == {"goal": GOAL}
    ask("我准备AI agent面试")
    assert not state(client)["suggestions"]
    ask("我" + OTHER, stream=True)
    item, = state(client)["suggestions"]
    assert item["value"] == OTHER and state(client)["profile"]["goal"] == GOAL
    assert decide(client, item, True).json()["profile"] == {"goal": OTHER}
    saved, = state(client)["items"]
    assert saved["value"] == OTHER and saved["version"] == 2
    ask()
    assert switch(client, "off") == {
        "items": [saved],
        "mode": "off", "profile": {"goal": OTHER}, "suggestions": [], "processing": False,
    }


def test_owner_and_consent(client, login, chat, ask):
    switch(client, "review")
    ask()
    item, = state(client)["suggestions"]
    login("other255")
    assert state(client)["mode"] == "off"
    assert state(client)["suggestions"] == []
    assert decide(client, item, True).status_code == 404
    assert decide(client, item, False).status_code == 404
    assert client.put(MODE, json={"mode": "auto", "user_id": chat[0]}).status_code == 422
    assert client.put(MODE, json={"mode": "invalid"}).status_code == 422
    assert decide(client, item, "yes").status_code == 422
    assert proactive_memory.snapshot(chat[0])["suggestions"] == [item]


def test_no_cookie(client):
    assert client.get(MODE).status_code == 401
    assert client.put(MODE, json={"mode": "auto"}).status_code == 401
    assert decide(client, {"id": 1}, True).status_code == 401


def test_skip_private_and_non_chat(client, chat, ask, monkeypatch):
    switch(client, "auto")
    for text in ["我的密码是123", "我的电话是 138 1234 5678", "我的邮箱 foo@example.org",
                 "我的 API_KEY 是 abc", "不要记住我在准备面试", "视频检测怎么做？"]:
        ask(text)
    monkeypatch.setattr(chats, "run_research", lambda *args: {"answer": "论文"})
    client.post(chat[2] + "/chat", json={
        "content": "我" + GOAL, "research_condition": "benchmark",
    }).raise_for_status()
    client.post(chat[2] + "/chat/image", data={"content": "我" + GOAL},
                files={"file": ("img.png", b"test", "image/png")}).raise_for_status()
    monkeypatch.setattr(chats, "stream_text", lambda *args: iter([]))
    assert '"error"' in ask(stream=True).text
    assert not ask.extractions
    assert not state(client)["profile"]


def test_cancel_during_generation_and_extraction(client, chat, ask, monkeypatch):
    switch(client, "auto")
    user = chat[0]

    def change_during_chat(*args, **kwargs):
        proactive_memory.set_mode(user, "off")
        proactive_memory.set_mode(user, "auto")
        return {"answer": "OK"}

    monkeypatch.setattr(chats, "generate", change_during_chat)
    ask()
    assert not ask.extractions

    def delete_during_extraction(*args):
        assert proactive_memory.snapshot(user)["processing"]
        proactive_memory.long_memory.forget_field(user, "goal")
        return {"answer": json.dumps({"candidates": [{"field": "goal", "value": GOAL}]})}

    client.put(BASE + "/goal", json={"value": OTHER, "confirmed": True}).raise_for_status()
    monkeypatch.setattr(memory_extractor, "generate", delete_during_extraction)
    ask(stream=True)
    assert state(client) == {"mode": "auto", "profile": {}, "items": [], "suggestions": [], "processing": False}


def test_reenable_does_not_authorize_an_old_request(client, chat, ask, monkeypatch):
    switch(client, "auto")
    during = []

    def revoke(*args):
        during.append(proactive_memory.snapshot(chat[0])["processing"])
        proactive_memory.set_mode(chat[0], "off")
        proactive_memory.set_mode(chat[0], "auto")
        return {"answer": json.dumps({"candidates": [{"field": "goal", "value": GOAL}]})}

    monkeypatch.setattr(memory_extractor, "generate", revoke)
    ask(stream=True)
    assert during == [True]
    assert state(client) == {"mode": "auto", "profile": {}, "items": [], "suggestions": [], "processing": False}


def test_manual_edit_supersedes_old_suggestion(client, ask):
    switch(client, "review")
    ask()
    old, = state(client)["suggestions"]
    client.put(BASE + "/goal", json={"value": OTHER, "confirmed": True}).raise_for_status()
    assert decide(client, old, True).status_code == 404
    assert state(client)["profile"] == {"goal": OTHER}
    assert not state(client)["suggestions"]


def test_bad_extraction_keeps_chat(client, chat, ask, monkeypatch):
    switch(client, "auto")
    for reply in ["bad json", '{"candidates": []}',
                  '{"candidates":[{"field":"goal","value":"编造的目标"}]}']:
        monkeypatch.setattr(memory_extractor, "generate", lambda *args: {"answer": reply})
        assert ask().json()["answer"] == "模拟回复"
        assert state(client) == {"mode": "auto", "profile": {}, "items": [], "suggestions": [], "processing": False}
    assert len(client.get(chat[2]).json()["messages"]) == 6
