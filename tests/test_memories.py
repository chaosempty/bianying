import json

import pytest

from app.routers import conversations as chats, memories
from app.services import memory_extractor
from app.services.long_memory import long_memory

BASE = "/me/memories"
FIELD = BASE + "/goal"
TEXT = "我希望系统学习视频取证"
VALUE = "学习视频取证"


def put(client, value=VALUE):
    return client.put(FIELD, json={"value": value, "confirmed": True})


def fake_cloud(monkeypatch, answer):
    monkeypatch.setattr(memories, "get_model_config", lambda m: {"api_key": "test"})

    def generate(model, messages):
        assert model == "deepseek"
        assert len(messages) == 2
        assert messages[1] == {"role": "user", "content": TEXT}
        return {"answer": answer}

    monkeypatch.setattr(memory_extractor, "generate", generate)


def preview(client):
    return client.post(BASE + "/preview", json={"text": TEXT, "model": "deepseek"})


def test_preview_then_confirm(client, chat, monkeypatch):
    candidate = {"field": "goal", "value": VALUE}
    fake_cloud(monkeypatch, json.dumps({"candidate": candidate}))
    assert preview(client).json() == {"candidate": candidate}
    assert client.get(BASE).json() == {}
    for flag in (False, 1, "true"):
        r = client.put(FIELD, json={"value": VALUE, "confirmed": flag})
        assert r.status_code == 422
    assert client.get(BASE).json() == {}
    put(client).raise_for_status()
    assert client.get(BASE).json() == {"goal": VALUE}


@pytest.mark.parametrize("answer", [
    "not json",
    '{"candidate":{"field":"goal","value":"成为医生"}}',
    '{"candidate":{"field":"password","value":"学习视频取证"}}',
    '{"candidate":null,"user_id":"other"}',
])
def test_bad_response_never_writes(client, chat, monkeypatch, answer):
    fake_cloud(monkeypatch, answer)
    assert preview(client).status_code == 502
    assert client.get(BASE).json() == {}


def test_abstain_and_manual_fallback(client, chat, monkeypatch):
    fake_cloud(monkeypatch, '{"candidate":null}')
    assert preview(client).json() == {"candidate": None}
    monkeypatch.setattr(memories, "get_model_config", lambda m: {"api_key": ""})
    assert preview(client).status_code == 503
    assert client.get(BASE).json() == {}
    put(client).raise_for_status()


@pytest.mark.parametrize("stream", [False, True])
def test_cross_session_update_delete(client, chat, monkeypatch, stream):
    sent = []

    def answer(model, messages, **kwargs):
        sent.append(messages)
        return {"answer": "测试回复", "model": "test", "total_tokens": 0}

    def chunks(model, messages):
        sent.append(messages)
        yield "测试回复"

    monkeypatch.setattr(chats, "generate", answer)
    monkeypatch.setattr(chats, "stream_text", chunks)
    for value in (VALUE, "准备后端面试", None):
        if value:
            put(client, value).raise_for_status()
        else:
            client.delete(FIELD).raise_for_status()
        session = client.post("/conversations", json={"title": "空白会话"}).json()
        url = "/conversations/" + session["conversation_id"]
        suffix = "/chat/stream" if stream else "/chat"
        r = client.post(url + suffix, json={"content": "举个例子"})
        r.raise_for_status()
        if stream:
            assert '"done"' in r.text
        prompt = sent[-1]
        if value:
            assert value not in prompt[0]["content"]
            assert json.loads(prompt[-1]["content"]) == {
                "profile": {"goal": value}, "question": "举个例子",
            }
        else:
            assert prompt[-1]["content"] == "举个例子"
        assert client.get(url).json()["messages"][0]["content"] == "举个例子"


def test_owner_only(client, chat, login):
    put(client).raise_for_status()
    login("guest25")
    assert client.get(BASE).json() == {}
    assert client.delete(FIELD).status_code == 404
    assert client.put(FIELD, json={
        "value": "覆盖", "confirmed": True, "user_id": chat[0],
    }).status_code == 422
    put(client, "另一个目标").raise_for_status()
    assert long_memory.profile(chat[0]) == {"goal": VALUE}


def test_login_required(client):
    assert client.get(BASE).status_code == 401
    assert preview(client).status_code == 401
    assert put(client).status_code == 401
    assert client.delete(FIELD).status_code == 401


def test_reject_invalid_fields_and_values(client, chat):
    for value in ("   ", "第一行\n第二行", "x" * 81):
        assert put(client, value).status_code == 422
    assert client.put(FIELD, json={"value": VALUE}).status_code == 422
    assert client.put(BASE + "/password", json={
        "value": "test", "confirmed": True,
    }).status_code == 422
    assert client.get(BASE).json() == {}


def test_no_dynamic_profile_in_image_or_research(client, chat, monkeypatch):
    _, _, path = chat
    put(client).raise_for_status()
    client.put("/me/preferences/answer_style", json={"value": "concise"}).raise_for_status()

    def image_reply(model, messages, *, image_tool):
        assert image_tool is not None
        assert "回答尽量简短" in messages[0]["content"]
        assert VALUE not in json.dumps(messages, ensure_ascii=False)
        assert messages[-1]["content"] == "请检测图片"
        return {"answer": "图片测试"}

    def research_reply(model, reports, condition, question):
        assert reports == [] and condition == "benchmark"
        assert question == "请查论文"
        return {"answer": "研究测试"}

    monkeypatch.setattr(chats, "generate", image_reply)
    monkeypatch.setattr(chats, "run_research", research_reply)
    client.post(path + "/chat/image", data={"content": "请检测图片"},
                files={"file": ("test.png", b"fixture", "image/png")}).raise_for_status()
    client.post(path + "/chat", json={
        "content": "请查论文", "research_condition": "benchmark",
    }).raise_for_status()
