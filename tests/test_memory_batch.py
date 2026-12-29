"""使用临时 SQLite 和固定模型输出，检查第 26 天的多条记忆。"""
import json

import pytest
from pydantic import ValidationError

from app.routers import conversations as chats
from app.services import memory_extractor as ex, memory_items, proactive_memory
from app.services.long_memory import long_memory
from app.services.video_jobs import database

BASE = "/me/memories"
MODE = BASE + "/proactive"
ITEMS = BASE + "/items"
FACTS = [
    ("experience", "计算机专业大三学生"),
    ("interest", "视频取证"),
    ("interest", "AI Agent"),
    ("goal", "准备后端面试"),
]
TEXT = "我是计算机专业大三学生，喜欢视频取证和 AI Agent，目标是准备后端面试"


def state(client):
    return client.get(MODE).raise_for_status().json()


def respond(client, suggestion, accept=True):
    return client.post(f"{BASE}/suggestions/{suggestion['id']}", json={"accept": accept})


def delete(client, item, confirmed=True):
    return client.request("DELETE", f"{ITEMS}/{item['memory_id']}",
                          json={"confirmed": confirmed, "version": item["version"]})


def edit(client, item, value):
    return client.put(f"{ITEMS}/{item['memory_id']}", json={
        "confirmed": True, "value": value, "version": item["version"],
    })


def add(client, field, value):
    return client.post(ITEMS, json={"field": field, "value": value, "confirmed": True})


@pytest.fixture
def send(client, chat, monkeypatch):
    client.put(MODE, json={"mode": "review"}).raise_for_status()
    prompts = []

    def answer(model, messages, **kwargs):
        prompts.append(messages)
        return {"answer": "已收到"}

    monkeypatch.setattr(chats, "generate", answer)
    monkeypatch.setattr(chats, "stream_text", lambda *args: iter([answer(*args)["answer"]]))

    def run(facts=FACTS, text=TEXT, *, stream=True):
        calls = []

        def generate(model, messages):
            calls.append((model, messages[-1]["content"], len(messages)))
            return {"answer": json.dumps({
                "candidates": [{"field": field, "value": value} for field, value in facts],
            })}

        monkeypatch.setattr(ex, "generate", generate)
        suffix = "/chat/stream" if stream else "/chat"
        res = client.post(chat[2] + suffix, json={"content": text, "model": "deepseek"})
        res.raise_for_status()
        assert calls == [("deepseek", text, 2)]
        assert not state(client)["processing"]
        return state(client)

    run.prompts = prompts
    return run


def test_one_turn_four_decisions_then_cross_session(client, send):
    result = send()
    assert not result["items"]
    pending = result["suggestions"]
    assert {s["action"] for s in pending} == {"ADD"}
    assert len({s["id"] for s in pending}) == 4
    assert len({s["message_id"] for s in pending}) == 1
    assert send(stream=False)["suggestions"] == pending
    for i, suggestion in enumerate(pending):
        snapshot = respond(client, suggestion, suggestion["field"] != "experience").raise_for_status().json()
        assert len(snapshot["suggestions"]) == 3 - i
        assert respond(client, suggestion).status_code == 404
    assert len(snapshot["items"]) == 3
    assert client.delete(BASE + "/interest").status_code == 409
    assert client.put(BASE + "/interest", json={"value": "覆盖", "confirmed": True}).status_code == 409
    send([("skill", "Python")], "我掌握Python")
    cid = client.post("/conversations", json={"title": "新会话"}).json()["conversation_id"]
    client.post(f"/conversations/{cid}/chat", json={"content": "请举例"}).raise_for_status()
    injected = json.loads(send.prompts[-1][-1]["content"])
    assert injected["question"] == "请举例"
    assert set(injected["profile"]) == {"interest", "goal"}
    assert set(injected["profile"]["interest"]) == {"AI Agent", "视频取证"}
    assert injected["profile"]["goal"] == "准备后端面试"


def test_auto_dedup_update_delete_and_ambiguous_facts(client, send):
    client.put(MODE, json={"mode": "auto"}).raise_for_status()
    old = send()["items"]
    assert len(old) == 4
    new = send([("interest", "AI agent。"), ("interest", "计算机视觉"),
                ("interest", "计算机视觉"), ("goal", "准备算法面试"), ("project", "辨影")],
               "我喜欢 AI agent。还喜欢计算机视觉，目标是准备算法面试，在做辨影")
    assert len(new["items"]) == 6
    suggestion, = new["suggestions"]
    goal = next(item for item in old if item["field"] == "goal")
    assert suggestion["action"] == "UPDATE" and suggestion["target_id"] == goal["memory_id"]
    assert new["profile"]["goal"] == "准备后端面试"
    updated = respond(client, suggestion).json()
    assert updated["profile"]["goal"] == "准备算法面试"
    assert delete(client, goal).status_code == 409
    assert edit(client, goal, "旧页面提交").status_code == 409
    current = next(row for row in updated["items"] if row["field"] == "goal")
    assert current["memory_id"] == goal["memory_id"] and current["version"] == 2
    target = next(item for item in old if item["value"] == "视频取证")
    assert delete(client, target, False).status_code == 422
    delete(client, target).raise_for_status()
    assert delete(client, target).status_code == 404
    result = send([("goal", "考研"), ("goal", "找工作"), ("skill", "Python"), ("skill", "虚构")],
                  "我想考研或找工作，熟悉Python")
    assert not result["suggestions"]
    assert {item["value"] for item in result["items"]} == {
        "准备算法面试", "计算机专业大三学生", "AI Agent", "计算机视觉", "辨影", "Python",
    }


def test_manual_edit_by_id_and_isolation(client, chat, login, send):
    add(client, "skill", "C++").raise_for_status()
    first, = client.get(ITEMS).json()
    add(client, "skill", "C#").raise_for_status()
    assert add(client, "skill", "C＃").status_code == 409
    assert edit(client, first, "C#").status_code == 409
    assert edit(client, first, "Python").status_code == 200
    assert client.get(ITEMS).json()[0]["version"] == 2
    proposed = send()["suggestions"]
    login("guest26")
    assert client.get(ITEMS).json() == []
    assert edit(client, first, "盗改").status_code == 404
    assert delete(client, first).status_code == 404
    assert respond(client, proposed[0]).status_code == 404
    assert len(proactive_memory.snapshot(chat[0])["suggestions"]) == 4
    assert {i["value"] for i in long_memory.list_items(chat[0])} == {"Python", "C#"}


def test_migrate_old_profile_and_proposals_only_once(client, chat):
    user = chat[0]
    with database() as db:
        # 此处仅修改 conftest 创建的临时库，模拟升级前的状态。
        db.execute("DELETE FROM memory_migrations")
        db.execute("INSERT INTO memory_settings(user_id,mode) VALUES (?, 'auto')", (user,))
        db.execute("INSERT INTO user_profiles(user_id,field,value) VALUES (?, 'goal','考研')", (user,))
        db.execute("INSERT INTO memory_suggestions VALUES (?, 'goal','就业', 90)", (user,))
        db.execute("INSERT INTO memory_suggestions VALUES (?, 'interest','摄影', 92)", (user,))
    long_memory.init_profiles()
    long_memory.init_profiles()
    result = state(client)
    assert len(result["items"]) == 1
    assert {s["action"] for s in result["suggestions"]} == {"ADD", "UPDATE"}
    for s in result["suggestions"]:
        respond(client, s, False).raise_for_status()
    delete(client, result["items"][0]).raise_for_status()
    long_memory.init_profiles()
    assert not state(client)["items"] and not state(client)["suggestions"]


def test_batch_validation_no_partial_write(client, send, monkeypatch):
    client.put(MODE, json={"mode": "auto"}).raise_for_status()
    assert not send(FACTS * 2)["items"]
    assert not send(FACTS + [("password", "test")])["items"]
    original = memory_items.insert_item

    def fail_second(conn, user, field, value):
        if field == "interest":
            raise RuntimeError("模拟写入失败")
        original(conn, user, field, value)

    monkeypatch.setattr(memory_items, "insert_item", fail_second)
    assert not send()["items"]
    with pytest.raises(ValidationError):
        ex.Batch.model_validate({"candidates": [{"field": "skill", "value": "A", "action": "DELETE"}]})


def test_stale_proposal_and_context_limit(client, chat, send):
    add(client, "goal", "考研").raise_for_status()
    suggestion, = send([("goal", "就业")], "我的目标是就业")["suggestions"]
    with database() as db:
        db.execute("UPDATE memory_items SET version = version + 1 WHERE user_id = ?", (chat[0],))
    assert respond(client, suggestion).status_code == 409
    assert state(client)["profile"]["goal"] == "考研"
    for i in range(12):
        add(client, "project", f"练习项目{i}").raise_for_status()
    profile = long_memory.chat_profile(chat[0])
    assert profile["goal"] == "考研" and len(profile["project"]) == 9
    assert len(client.get(ITEMS).json()) == 13
