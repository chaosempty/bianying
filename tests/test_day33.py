import json
from io import BytesIO
from unittest.mock import Mock

from fastapi import UploadFile

from app.agents import assistant, chat_graph, video_supervisor as sup
from app.core.context import AgentContext
from app.services import chat_video, conversations, video_followup as flow, video_jobs as jobs
from app.services.report_review import PROFILES


def start(chat, rid, detector="both", question="解释结果"):
    uid, cid, _ = chat
    video = UploadFile(file=BytesIO(b"1234ftypisom1234"), filename="demo.mp4")
    ctx = chat_video.save_video(AgentContext(uid, cid, rid), video)
    chat_video.submit(ctx, detector)
    last = conversations.get_chat_context(cid, uid)["last_id"]
    return conversations.save_turn(cid, uid, question, "已提交", last, followup=(rid, "qwen"))


def finish(fail=False):
    job = jobs.claim_video_job()
    assert job
    if fail:
        jobs.finish_video_job(job["job_id"], error="测试失败")
        return job["job_id"]
    model = "D3" if job["model"] == "d3" else "AIGVDet"
    score = {"raw_score": 1.55, "score_direction": "lower_more_synthetic"} if model == "D3" else {
        "raw_score": 0.77, "score_direction": "higher_more_synthetic"}
    jobs.finish_video_job(job["job_id"], result_json=json.dumps({
        **score, "model": model, "profile": PROFILES[model], "input_sha256": "a"*64,
        "filename": "private.mp4", "sampled_frames": 16,
    }))


def test_freeze_reuse_recover_and_poll(client, chat, monkeypatch):
    gen = Mock(return_value={"answer": "测试解读"})
    monkeypatch.setattr(sup, "generate", gen)
    mid = start(chat, "r1")
    start(chat, "r2", "d3", "只检测")
    start(chat, "r3", "both")
    start(chat, "r4", "d3", "只检测")
    finish()
    assert flow.list_flows(*chat[:2])[0]["state"] == "waiting"
    assert flow.run_one()  # 第二份计划只有 D3，能先完成
    assert not flow.run_one()
    finish()
    assert jobs.claim_video_job() is None
    assert flow.claim()  # 模拟领取后退出
    flow.recover()
    assert flow.run_one() and not flow.run_one()
    path = chat[2] + "/videos/insights"
    rows = client.get(path).json()
    assert rows == client.get(path).json() and len(rows) == 2
    assert rows[0]["message_id"] == mid
    assert "D3" in rows[0]["answer"] and "AIGVDet" in rows[0]["answer"]
    assert gen.call_count == 1 and "private.mp4" not in str(gen.call_args)
    assert len(client.get(chat[2]).json()["messages"]) == 8  # 4 次发送，各一问一答


def test_cancel_scope_and_expiry(client, chat, login):
    mid = start(chat, "r1")
    path = f"/videos/insights/{mid}/cancel"
    other = client.post("/conversations", json={"title": "另一个会话"}).json()["conversation_id"]
    def cancel(base, value=True):
        return client.post(base + path, json={"confirmed": value}).status_code
    assert cancel("/conversations/" + other) == 409
    assert cancel(chat[2], False) == 422
    assert cancel(chat[2]) == 200 and cancel(chat[2]) == 409
    mid2 = start(chat, "r2")
    path = f"/videos/insights/{mid2}/cancel"
    with jobs.database() as db:
        db.execute("UPDATE video_flows SET expires=0 WHERE message_id=?", (mid2,))
    assert cancel(chat[2]) == 409
    assert not flow.run_one()
    assert flow.list_flows(*chat[:2])[-1]["state"] == "expired"
    mid3 = start(chat, "r3")
    path = f"/videos/insights/{mid3}/cancel"
    login("other33")
    assert cancel(chat[2]) == 409
    assert client.get(chat[2] + "/videos/insights").json() == []


def test_failure_retry_and_timeout(chat, monkeypatch):
    gen = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(sup, "generate", gen)
    start(chat, "r1")
    finish()
    jid = finish(fail=True)
    assert flow.run_one()
    assert flow.list_flows(*chat[:2])[0]["state"] == "partial"
    gen.assert_not_called()
    assert jobs.retry_video_job(jid, chat[0])
    assert not flow.run_one()
    finish()
    assert flow.run_one()
    assert "暂不可用" in flow.list_flows(*chat[:2])[0]["answer"]
    gen.assert_called_once()


def test_paper_branch(chat, monkeypatch):
    fake = Mock()
    fake.invoke.return_value = {"result": {"answer": "有核验来源", "sources": [{"page": 5}]}}
    monkeypatch.setattr(sup.research, "workflow", fake)
    start(chat, "r1", question="解释并查 D3 的 GenVideo 基准论文")
    finish()
    finish()
    assert flow.run_one()
    params = fake.invoke.call_args.args[0]
    assert params["condition"] == "benchmark" and len(params["reports"]) == 1
    assert "input_sha256" not in str(params)
    assert flow.list_flows(*chat[:2])[0]["sources"] == [{"page": 5}]


def test_local_score_directions_and_opt_out(chat, monkeypatch):
    gen = Mock()
    monkeypatch.setattr(sup, "generate", gen)
    start(chat, "r1", question="双模型检测，不要解读")
    finish()
    finish()
    assert flow.run_one()
    text = flow.list_flows(*chat[:2])[0]["answer"]
    assert "1.5500，越低越偏向合成" in text
    assert "0.7700，越高越偏向合成" in text
    assert "缺少适用的单条视频阈值" in text
    gen.assert_not_called()


def test_uncommitted_receipt_cannot_start_followup(chat):
    uid, cid, _ = chat
    video = UploadFile(file=BytesIO(b"1234ftypisom1234"), filename="demo.mp4")
    ctx = chat_video.save_video(AgentContext(uid, cid, "pending"), video)
    chat_video.submit(ctx, "d3")
    finish()
    assert not flow.run_one()
    assert not flow.list_flows(uid, cid)
    with jobs.database() as db:
        db.execute("UPDATE video_flows SET expires=0")
    assert not flow.run_one()
    with jobs.database() as db:
        assert db.execute("SELECT COUNT(*) FROM video_flows").fetchone()[0] == 0


def test_http_roundtrip(client, chat, monkeypatch):
    schema = {"name": "submit_video", "parameters": {"type": "object"}}
    call = {"id": "c1", "type": "function",
            "function": {"name": "submit_video", "arguments": '{"detector":"both"}'}}
    monkeypatch.setattr(chat_graph, "available_tools", lambda *a, **k: [
        {"type": "function", "function": schema}])
    monkeypatch.setattr(assistant, "respond", lambda *a, **k: ("", [call]))
    monkeypatch.setattr(assistant.media_client, "run_media",
                        lambda ctx, batch, pending: {"c1": chat_video.submit(ctx, "both")})
    response = client.post(chat[2]+"/chat/assistant", data={"content": "只检测，两个模型"},
                           files={"file": ("a.mp4", b"1234ftypisom1234", "video/mp4")})
    last = json.loads(response.text.strip().splitlines()[-1][6:])
    assert last["type"] == "done", last
    assert not flow.run_one()
    finish()
    finish()
    assert flow.run_one()
    card = client.get(chat[2]+"/videos/insights").json()[0]
    assert card["message_id"] == last["message_id"] and card["state"] == "done"
    assert len(client.get(chat[2]).json()["messages"]) == 2
