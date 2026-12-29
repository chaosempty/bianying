"""加速第一天。仅可选联调用本地数据库，所有云端调用均替换。"""
import json
import os
from unittest.mock import Mock

import pytest

from app.agents import research, assistant
from app.agents.research_intent import select_research
from app.core.config import settings
from app.services import memory_index, video_jobs
from app.services.long_memory import long_memory


def ask(client, path, text):
    response = client.post(path + "/chat/assistant", data={"content": text})
    response.raise_for_status()
    events = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
    assert events[-1]["type"] == "done", events
    return events[-1]


def stub_generation(monkeypatch):
    fake = Mock(return_value={"answer": "解释方法", "total_tokens": 1})
    monkeypatch.setattr(research, "generate", fake)
    monkeypatch.setattr(assistant, "respond", Mock(side_effect=AssertionError("不应走普通模型")))
    return fake


@pytest.mark.skipif(os.environ.get("BIANYING_TEST_RESEARCH") != "1", reason="需要本机 E5、Milvus 和 Neo4j")
def test_real_research_and_memory(client, chat, monkeypatch, login):
    fake = stub_generation(monkeypatch)
    monkeypatch.setattr(settings, "MEMORY_VECTOR_ENABLED", True)
    uid, _, path = chat
    owners = [uid]
    names = ["摄影和相机镜头", "滑雪", "游泳", "篮球", "游艇", "面食", "数独",
             "足球", "武术", "旅游", "吉他", "围棋"]
    for value in names:
        long_memory.add_item(uid, "interest", value)
    try:
        new = client.post("/conversations", json={"title": "新会话"}).json()["conversation_id"]
        profile = long_memory.chat_profile(uid, "我喜欢用什么器材拍照片？")
        assert names[0] in profile["interest"] and len(profile["interest"]) <= 3
        result = ask(client, "/conversations/" + new, "对照刚才的报告和 JPEG Q60 论文结果")
        assert {s["kind"] for s in result["sources"]} == {"passage"}
        answer = client.get("/conversations/" + new).json()["messages"][-1]["content"]
        assert "jpeg_q60" in answer and "缺少同条件" in answer and "百分点" not in answer
        result = ask(client, path, "请查 GenVideo 基准论文，D3 和 AIGVDet 的 mAP 差多少？")
        assert {s["kind"] for s in result["sources"]} == {"table", "passage"}
        table = result["sources"][0]
        assert table["setting"] == "benchmark" and table["chunk_ids"]
        assert "profile" in json.loads(fake.call_args.args[1][-1]["content"])
        item = long_memory.list_items(uid)[-1]
        assert long_memory.forget_item(uid, item["memory_id"], item["version"])
        assert names[0] not in str(long_memory.chat_profile(uid, "拍照片"))
        with memory_index.connection() as db:
            assert not db.get(memory_index.COLLECTION, ids=[memory_index.key(uid, item["memory_id"])],
                              consistency_level="Strong")
        other = login("other31")
        owners.append(other)
        long_memory.add_item(other, "interest", "人像拍摄")
        assert long_memory.chat_profile(other, "相机") == {"interest": "人像拍摄"}
        peer = long_memory.list_items(other)[0]
        long_memory.edit_item(other, peer["memory_id"], 1, "电影")
        assert long_memory.chat_profile(other, "电影") == {"interest": "电影"}
        with memory_index.connection() as db:
            indexed = db.get(memory_index.COLLECTION, ids=[memory_index.key(other, peer["memory_id"])],
                             output_fields=["version"], consistency_level="Strong")
            assert indexed[0]["version"] == 2
    finally:
        with memory_index.connection() as db:
            for owner in owners:
                db.delete(memory_index.COLLECTION, filter="owner == " + json.dumps(owner))


@pytest.mark.parametrize("question, expected", [
    ("对照刚才的报告和 JPEG Q60 论文结果", "jpeg_q60"),
    ("D3 在 JPEG 质量因子为１００ 的评测如何？", "jpeg_q100"),
    ("D3 论文里和 AIGVDet 比如何？", "benchmark"),
    ("D3 分数越高越假吗？", None),
    ("JPEG 是什么？", None),
    ("图片质量80分是什么概念？", None),
    ("不用查论文，解释下 D3", None),
])
def test_route(question, expected):
    assert select_research(question) == (expected, "")


@pytest.mark.parametrize("question", [
    "JPEG Q80 的论文数据", "Q60 和 Q100 相差多少", "D3 压缩实验",
    "D3 在 EvalCrafter 的实验", "基准和 JPEG Q60", "JPEG Q60/100",
])
def test_unsupported(question):
    condition, clarification = select_research(question)
    assert condition is None and clarification


def test_auto_research(client, chat, monkeypatch):
    uid, _, path = chat
    fake = stub_generation(monkeypatch)
    long_memory.add_item(uid, "interest", "摄影")
    long_memory.set_preference(uid, "answer_style", "concise")
    calls = []

    async def lookup(condition):
        calls.append(condition)
        return {"compare_d3": {"status": "no_pair"}, "search_d3": {"status": "ok", "hits": [
            {"chunk_id": "part-1", "text": "sample", "url": "https://openaccess.thecvf.com/demo", "page": 1},
        ]}}

    monkeypatch.setattr(research, "retrieve", lookup)
    with video_jobs.database() as db:
        db.execute("""
            INSERT INTO video_jobs(job_id, filename, model, status, result_json, user_id)
            VALUES ('sample', 'private.mp4', 'd3', 'succeeded', ?, ?)
        """, (json.dumps({"model": "D3", "raw_score": 1.2, "filename": "private.mp4"}), uid))
    client.put(path + "/reports/video-sample").raise_for_status()
    result = ask(client, path, "对照刚才的报告和 JPEG Q60 论文结果")
    assert result["sources"][0]["chunk_id"] == "part-1"
    saved = client.get(path).json()["messages"]
    assert len(saved) == 2 and saved[-1]["sources"] == result["sources"]
    assert "无法给出差值" in saved[-1]["content"]
    assert fake.call_count == 2
    assert "raw_score" in str(fake.call_args_list) and "private.mp4" not in str(fake.call_args_list)
    for call in fake.call_args_list:
        messages = call.args[1]
        assert "简短" in messages[0]["content"] and "摄影" not in messages[0]["content"]
        assert json.loads(messages[-1]["content"])["profile"] == {"interest": "摄影"}
    assert not ask(client, path, "JPEG Q80 实验")["sources"]
    assert "暂时没有" in client.get(path).json()["messages"][-1]["content"]
    assert calls == ["jpeg_q60"] and fake.call_count == 2


def test_account_and_version_check(client, chat, monkeypatch):
    uid = chat[0]
    long_memory.add_item(uid, "interest", "摄影")
    long_memory.add_item(uid, "skill", "钢琴")
    newer, older = long_memory.list_items(uid)
    monkeypatch.setattr(settings, "MEMORY_VECTOR_ENABLED", True)

    def search(owner, rows, question):
        assert owner == uid and question == "相机"
        long_memory.edit_item(uid, newer["memory_id"], 1, "小提琴")
        return [dict(newer, owner=uid), dict(older, owner="other"),
                dict(older, owner=uid, value="不可信文字")]

    monkeypatch.setattr(memory_index, "search", search)
    assert long_memory.chat_profile(uid, "相机") == {"interest": "摄影"}
    monkeypatch.setattr(memory_index, "search", Mock(side_effect=OSError))
    assert long_memory.chat_profile(uid, "相机") == {"interest": "摄影", "skill": "小提琴"}


def test_deleted_last_while_offline(chat, monkeypatch):
    uid = chat[0]
    long_memory.add_item(uid, "interest", "摄影")
    row = long_memory.list_items(uid)[0]
    assert long_memory.forget_item(uid, row["memory_id"], row["version"])
    assert long_memory.needs_cleanup(uid)
    monkeypatch.setattr(settings, "MEMORY_VECTOR_ENABLED", True)
    search = Mock(return_value=[dict(row, owner=uid)])
    monkeypatch.setattr(memory_index, "search", search)
    assert long_memory.chat_profile(uid, "拍照") == {}
    search.assert_called_once_with(uid, [], "拍照")
    assert not long_memory.needs_cleanup(uid)


def test_forget(client, chat, monkeypatch, login):
    uid, _, path = chat
    stub_generation(monkeypatch)
    long_memory.add_item(uid, "interest", "摄影")
    long_memory.add_item(uid, "interest", "风景摄影")
    assert "token" not in ask(client, path, "忘掉摄影")["memory_review"]
    other = client.post("/conversations", json={"title": "其他会话"}).json()["conversation_id"]

    def preview():
        return ask(client, path, "忘掉风景摄影这条兴趣")["memory_review"]["token"]

    def decide(token, accept=True, target=path):
        return client.post(target + "/memory/decision", json={"token": token, "accept": accept})

    first = preview()
    assert decide(first, target="/conversations/" + other).status_code == 409
    assert decide(first, "true").status_code == 422
    assert decide(first, False).json() == {"deleted": False}
    assert decide(first).status_code == 409 and len(long_memory.list_items(uid)) == 2
    expired = preview()
    with video_jobs.database() as db:
        db.execute("UPDATE memory_forget_requests SET expires_at=0 WHERE token=?", (expired,))
    assert decide(expired).status_code == 409
    stale = preview()
    row = long_memory.list_items(uid)[0]
    long_memory.edit_item(uid, row["memory_id"], 1, "户外风景摄影")
    assert decide(stale).status_code == 409
    assert decide(preview()).json() == {"deleted": True}
    assert long_memory.chat_profile(uid) == {"interest": "摄影"}
    assert client.get(path).json()["messages"] == []
    last = ask(client, path, "忘掉摄影")["memory_review"]["token"]
    login("another31")
    assert decide(last).status_code == 409
    assert long_memory.chat_profile(uid) == {"interest": "摄影"}
