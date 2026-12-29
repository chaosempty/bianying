"""聊天入口测试。模拟云端与视觉推理，保留文件校验、SQLite 事务和本机 MCP 集成。"""
import json
import os
from pathlib import Path
from contextlib import nullcontext
from io import BytesIO
from subprocess import TimeoutExpired
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.core.config import settings
from app.services import conversations, image_detection, llm, memory_extractor
from app.tools import mcp_adapter


def chunk(text="", finish=None, calls=None):
    return NS(choices=[NS(delta=NS(content=text, tool_calls=calls), finish_reason=finish)])


def call(name, args, index=0, first=True):
    return NS(id=f"call-{index}" if first else None, type="function", index=index,
              function=NS(name=name, arguments=args))


def choose(*calls):
    return nullcontext([chunk(finish="tool_calls", calls=calls)])


def answer(text="检测解读"):
    return nullcontext([chunk(text), chunk(finish="stop")])


def events(response):
    response.raise_for_status()
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def png(color="red"):
    buf = BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, "PNG")
    return {"file": ("private-image.png", buf.getvalue(), "image/png")}


@pytest.fixture
def bot(chat, monkeypatch):
    monkeypatch.setattr(settings, "DEFAULT_MODEL", "qwen")
    monkeypatch.setattr(settings, "DASHSCOPE_API_KEY", "")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "mock")
    # 主进程中的视觉模型替身需要与 MCP 工具共享同一个 Python 进程。
    from mcp.shared.memory import create_connected_server_and_client_session
    from app.agents.media_server import build_server
    from app.tools import media_client

    def memory_session(ctx):
        return create_connected_server_and_client_session(build_server(ctx))

    monkeypatch.setattr(media_client, "media_session", memory_session)
    sdk = MagicMock()
    monkeypatch.setattr(llm, "OpenAI", sdk)
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    executed = []
    for key, (name, _) in image_detection.IMAGE_DETECTORS.items():
        def run(path, key=key):
            assert path.is_file()
            executed.append(key)
            return 0.29 if key == "cnn_detection" else 0.88
        monkeypatch.setitem(image_detection.IMAGE_DETECTORS, key, (name, run))
    return NS(create=create, executed=executed, path=chat[2], url=chat[2] + "/chat/assistant")


def test_mcp_compare_after_overlap(client, bot):
    bot.create.side_effect = [
        choose(call("detect_image", '{"detector":"cnn_detection"}'),
               call("detect_image", '{"detector":"both"}', 1)),
        answer(), choose(call("compare_reports", "{}")), answer("参考信号相反"),
    ]
    first = events(client.post(bot.url, files=png()))
    assert len(first[-1]["detections"]) == 2
    second = events(client.post(bot.url, data={"content": "这两个模型的结果一致吗？"}))
    assert second[-1]["type"] == "done"
    result = json.loads(bot.create.call_args.kwargs["messages"][-1]["content"])
    assert result["relation"] == "disagree"
    assert bot.executed == ["cnn_detection", "universal_fake_detect"]


def test_plain_text_and_missing_attachment(client, bot):
    bot.create.side_effect = [answer("概念解释"), choose(call("request_image", "{}"))]
    first = events(client.post(bot.url, data={"content": "什么是检测分数？"}))
    assert first[-1]["type"] == "done"
    assert bot.create.call_args.kwargs["model"] == settings.DEEPSEEK_MODEL
    second = events(client.post(bot.url, data={"content": "检测一下图片"}))
    assert any("上传" in p.get("text", "") for p in second if p["type"] == "delta")
    assert not bot.executed
    assert len(client.get(bot.path).json()["messages"]) == 4


def test_split_tool_calls_double_detection_and_followup(client, bot):
    bot.create.side_effect = [
        nullcontext([chunk(calls=[call("detect_image", '{"detec')]),
                     chunk(calls=[call(None, 'tor":"both"}', first=False)], finish="tool_calls")]),
        answer(), choose(call("read_reports", '{"scope":"latest"}')), answer("原报告"),
    ]
    first = events(client.post(bot.url, files=png(), data={"content": "两种模型都测一下"}))
    assert first[-1]["type"] == "done"
    cards = first[-1]["detections"]
    assert [d["synthetic_score"] for d in cards] == [0.29, 0.88]
    detail = client.get(bot.path).json()
    assert detail["messages"][-1]["detections"] == cards
    assert [d["report_id"] for d in detail["reports"]] == [d["report_id"] for d in cards]
    second = events(client.post(bot.url, data={"content": "刚才哪两个结果？"}))
    assert second[-1]["type"] == "done"
    assert bot.executed == ["cnn_detection", "universal_fake_detect"]
    requests = [c.kwargs for c in bot.create.call_args_list]
    assert all("private-image" not in str(req) and "base64" not in str(req) for req in requests)
    assert "tools" not in requests[1]
    evidence = json.loads(requests[3]["messages"][-1]["content"])
    assert [r["model"] for r in evidence["rows"]] == ["UniversalFakeDetect", "CNNDetection"]
    assert evidence["relation"] == "disagree"


def test_same_detector_is_cached_and_file_only_works(client, bot):
    bot.create.side_effect = [
        choose(*(call("detect_image", '{"detector":"cnn_detection"}', i) for i in range(2))),
        answer(),
    ]
    response = events(client.post(bot.url, files=png()))
    assert len(response[-1]["detections"]) == 1
    assert len(bot.executed) == 1
    assert "检测" in client.get(bot.path).json()["messages"][0]["content"]


@pytest.mark.parametrize("invalid", [
    call("delete_profile", "{}"),
    call("detect_image", '{"detector":"d3"}'),
    call("detect_image", '{"detector":"cnn_detection","user_id":"another"}'),
    call("detect_image", '{"detector":'),
])
def test_validate_whole_batch_before_detection(client, bot, invalid):
    invalid.index, invalid.id = 1, "call-1"
    bot.create.side_effect = [choose(call("detect_image", '{"detector":"cnn_detection"}'), invalid)]
    result = events(client.post(bot.url, files=png()))
    assert result[-1]["type"] == "error"
    expected = "本轮不可用" if invalid.function.name == "delete_profile" else "参数校验失败"
    assert expected in result[-1]["text"]
    assert not bot.executed
    assert not client.get(bot.path).json()["messages"]


def test_invalid_input_and_account_boundary(client, login, bot):
    assert client.post(bot.url, data={"content": " "}).status_code == 422
    assert client.post(bot.url, files={"file": ("a.mp4", b"test")}).status_code == 415
    login("other27")
    assert client.post(bot.url, files=png()).status_code == 404
    bot.create.assert_not_called()


def test_partial_failure_does_not_save_detections(client, bot):
    bot.create.side_effect = [
        choose(call("detect_image", '{"detector":"cnn_detection"}')),
        nullcontext([chunk("中断", "length")]),
    ]
    assert events(client.post(bot.url, files=png()))[-1] == {"type": "error", "text": "模型输出未正常结束"}
    assert bot.executed == ["cnn_detection"]
    assert not client.get(bot.path).json()["reports"]
    assert not client.get("/reports").json()


def test_local_detector_timeout(client, bot, monkeypatch):
    failed = MagicMock(side_effect=TimeoutExpired("local", 120))
    monkeypatch.setitem(image_detection.IMAGE_DETECTORS, "cnn_detection", ("CNNDetection", failed))
    bot.create.side_effect = [choose(call("detect_image", '{"detector":"both"}'))]
    result = events(client.post(bot.url, files=png()))
    assert result[-1]["type"] == "error" and "本机图片检测超时" in result[-1]["text"]
    assert not client.get(bot.path).json()["reports"]
    assert not bot.executed


def test_automatic_memory_on_text_only(client, bot, monkeypatch):
    client.put("/me/memories/proactive", json={"mode": "auto"}).raise_for_status()
    bot.create.side_effect = [answer(), choose(call("detect_image", '{"detector":"cnn_detection"}')), answer()]
    extraction = MagicMock(return_value={"answer": '{"candidates":[{"field":"skill","value":"Python"}]}'})
    monkeypatch.setattr(memory_extractor, "generate", extraction)
    result = events(client.post(bot.url, data={"content": "我掌握了Python"}))
    assert result[-1]["memory_pending"]
    assert client.get("/me/memories/items").json()[0]["value"] == "Python"
    result = events(client.post(bot.url, files=png(), data={"content": "帮我检测"}))
    assert result[-1]["type"] == "done" and "memory_pending" not in result[-1]
    assert extraction.call_count == 1
    conversations.init_conversations()
    assert client.get(bot.path).json()["messages"][-1]["detections"]


def test_real_mcp_rule_round_trip(client, bot, monkeypatch):
    """模拟流式工具选择，实际经过 stdio 客户端和 FastMCP 子进程。"""
    execute = MagicMock(wraps=mcp_adapter.execute_mcp)
    monkeypatch.setattr(mcp_adapter, "execute_mcp", execute)
    bot.create.side_effect = [
        nullcontext([chunk(calls=[call("get_score_rule", '{"mod')]),
                     chunk(finish="tool_calls", calls=[call(None, 'el":"D3"}', first=False)])]),
        answer("D3 分数越低，合成信号越强。没有适用的单视频阈值。"),
    ]
    packets = events(client.post(bot.url, data={"content": "D3 越高越假吗？"}))
    assert packets[-1]["type"] == "done"
    assert any(p.get("text") == "正在查询模型分数规则" for p in packets)
    execute.assert_called_once_with("get_score_rule", {"model": "D3"})
    first, second = (c.kwargs for c in bot.create.call_args_list)
    tools = {item["function"]["name"]: item["function"] for item in first["tools"]}
    assert set(tools) == {"read_reports", "compare_reports", "request_image", "get_score_rule"}
    params = tools["get_score_rule"]["parameters"]
    assert params["additionalProperties"] is False
    assert set(params["properties"]["model"]["enum"]) == {"D3", "AIGVDet", "CNNDetection", "UniversalFakeDetect"}
    assert "tools" not in second
    result = second["messages"][-1]
    assert result["role"] == "tool" and result["tool_call_id"] == "call-0"
    assert json.loads(result["content"]) == {
        "status": "ok", "model": "D3", "media_type": "video", "score_field": "raw_score",
        "direction": "lower_more_synthetic", "threshold": None,
    }
    detail = client.get(bot.path).json()
    assert "单视频阈值" in detail["messages"][-1]["content"]
    assert not detail["reports"] and not bot.executed


@pytest.mark.parametrize("name,args,expected", [
    ("compare_d3", '{"condition":"benchmark"}', "本轮不可用"),
    ("search_d3", '{"query":"D3"}', "本轮不可用"),
    ("get_score_rule", '{"model":"other"}', "参数校验失败"),
    ("get_score_rule", '{"model":"D3","user_id":"somebody"}', "参数校验失败"),
    ("get_score_rule", '{}', "参数校验失败"),
])
def test_reject_mcp_batch_before_first_execution(client, bot, monkeypatch, name, args, expected):
    execute = MagicMock()
    monkeypatch.setattr(mcp_adapter, "execute_mcp", execute)
    bot.create.side_effect = [choose(call("get_score_rule", '{"model":"D3"}'), call(name, args, 1))]
    result = events(client.post(bot.url, data={"content": "比较一下规则"}))
    assert result[-1]["type"] == "error" and expected in result[-1]["text"]
    execute.assert_not_called()
    assert not client.get(bot.path).json()["messages"]


def test_duplicate_rule_once_two_call_ids(client, bot, monkeypatch):
    execute = MagicMock(return_value={
        "status": "ok", "model": "CNNDetection", "media_type": "image", "score_field": "synthetic_score",
        "direction": "higher_more_synthetic", "threshold": 0.5,
    })
    monkeypatch.setattr(mcp_adapter, "execute_mcp", execute)
    bot.create.side_effect = [
        choose(*(call("get_score_rule", '{"model":"CNNDetection"}', i) for i in range(2))),
        answer("参考分界为 0.5。"),
    ]
    result = events(client.post(bot.url, data={"content": "CNNDetection 的分界呢？"}))
    assert result[-1]["type"] == "done"
    execute.assert_called_once_with("get_score_rule", {"model": "CNNDetection"})
    replies = bot.create.call_args.kwargs["messages"][-2:]
    assert [msg["tool_call_id"] for msg in replies] == ["call-0", "call-1"]
    assert replies[0]["content"] == replies[1]["content"]


def test_knowledge_offline_keeps_media_tools(client, bot, monkeypatch):
    discovery = MagicMock(side_effect=TimeoutError)
    monkeypatch.setattr(mcp_adapter, "get_mcp_tools", discovery)
    bot.create.side_effect = [
        answer("你好"), choose(call("detect_image", '{"detector":"cnn_detection"}')), answer(),
        choose(call("read_reports", "{}")), answer("读到已有分数"),
    ]
    for kwargs in ({"data": {"content": "你好"}}, {"files": png()}, {"data": {"content": "刚才的分数"}}):
        assert events(client.post(bot.url, **kwargs))[-1]["type"] == "done"
    assert discovery.call_count == 2  # 图片请求不依赖知识 MCP
    assert bot.executed == ["cnn_detection"]
    first, image, _, followup, _ = [c.kwargs for c in bot.create.call_args_list]
    assert {t["function"]["name"] for t in first["tools"]} == {"read_reports", "compare_reports", "request_image"}
    assert followup["tools"] == first["tools"]
    assert [t["function"]["name"] for t in image["tools"]] == ["detect_image"]


def test_media_offline_keeps_plain_chat_and_blocks_detection(client, bot, monkeypatch):
    from app.tools import media_client
    monkeypatch.setattr(media_client, "get_media_tools", MagicMock(side_effect=TimeoutError))
    bot.create.side_effect = [answer("你好")]
    assert events(client.post(bot.url, data={"content": "你好"}))[-1]["type"] == "done"
    names = {t["function"]["name"] for t in bot.create.call_args.kwargs["tools"]}
    assert names == {"request_image", "get_score_rule"}
    assert events(client.post(bot.url, files=png()))[-1]["type"] == "error"
    bot.create.assert_called_once()
    assert not bot.executed


def test_rule_timeout_no_invented_threshold(client, bot, monkeypatch):
    monkeypatch.setattr(mcp_adapter, "execute_mcp", MagicMock(side_effect=TimeoutError("internal")))
    bot.create.side_effect = [choose(call("get_score_rule", '{"model":"D3"}'))]
    packets = events(client.post(bot.url, data={"content": "D3 阈值是多少？"}))
    assert packets[-1]["type"] == "done"
    bot.create.assert_called_once()
    text = client.get(bot.path).json()["messages"][-1]["content"]
    assert "无法核实" in text and "internal" not in text and "0.5" not in text


@pytest.mark.skipif(os.getenv("BIANYING_TEST_MODELS") != "1", reason="需 Redis 和两套本地权重")
def test_real_detectors_and_redis_over_stdio(client, chat, monkeypatch):
    """只模拟云端流式返回，经过真实路由、Redis 票据、stdio、视觉模型和 SQLite。"""
    from app.services.short_memory import memory
    monkeypatch.setattr(memory, "config", settings.model_copy(update={"REDIS_ENABLED": False}))
    monkeypatch.setattr(settings, "REDIS_ENABLED", True)
    monkeypatch.setattr(settings, "DEFAULT_MODEL", "deepseek")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "mock")
    sdk = MagicMock()
    monkeypatch.setattr(llm, "OpenAI", sdk)
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.side_effect = [
        choose(call("detect_image", '{"detector":"both"}')), answer(),
        choose(call("compare_reports", "{}")), answer("结果对照"),
    ]
    url = chat[2] + "/chat/assistant"
    with Path("samples/fake.png").open("rb") as stream:
        first = events(client.post(url, files={"file": ("fake.png", stream, "image/png")}))
    assert first[-1]["type"] == "done", first[-1]
    cards = first[-1]["detections"]
    assert {row["model"] for row in cards} == {"CNNDetection", "UniversalFakeDetect"}
    assert len(client.get(chat[2]).json()["reports"]) == 2
    second = events(client.post(url, data={"content": "对比这两份报告"}))
    assert second[-1]["type"] == "done", second[-1]
    assert len(client.get(chat[2]).json()["reports"]) == 2
    pair = json.loads(create.call_args.kwargs["messages"][-1]["content"])
    assert len(pair["rows"]) == 2
    assert pair["relation"] in {"agree", "disagree"}
    for request in create.call_args_list:
        for private in ("fake.png", "input_sha256", "attachment_id", "BIANYING_MEDIA_TICKET", chat[0], chat[1]):
            assert private not in str(request.kwargs)


def test_chat_video_lifecycle(client, chat, bot, login):
    from app.services import video_jobs as jobs
    from app.services.report_review import PROFILES

    url = chat[2] + "/videos/latest"
    # 本测试模拟两路推理，只验证 MP4 提交与状态，真实文件留给独立联调。
    clip = b"\x00\x00\x00\x18ftypisom12345678"
    for _ in range(2):
        bot.create.side_effect = [choose(call("submit_video", '{"detector":"both"}'))]
        result = events(client.post(bot.url, files={"file": ("flower.mp4", clip, "video/mp4")}))
        assert result[-1]["type"] == "done", result
    assert len(client.get(url).json()) == 2
    with jobs.database() as db:
        assert db.execute("SELECT COUNT(*) FROM video_jobs").fetchone()[0] == 2
    d3 = jobs.claim_video_job()
    assert d3["model"] == "d3"
    assert client.get(url).json()[0]["status"] == "running"

    bot.create.side_effect = [choose(call("video_status", "{}")), answer("正在检测")]
    assert events(client.post(bot.url, data={"content": "视频进度如何"}))[-1]["type"] == "done"
    jobs.finish_video_job(d3["job_id"], result_json=json.dumps({
        "model": "D3", "filename": "flower.mp4", "raw_score": 1.5,
        "score_direction": "lower_more_synthetic", "profile": PROFILES["D3"],
    }))
    second = jobs.claim_video_job()
    jobs.finish_video_job(second["job_id"], error="模拟失败")
    assert jobs.claim_video_job() is None
    assert client.get(chat[2]).json()["reports"][0]["report_id"] == "video-" + d3["job_id"]

    bot.create.side_effect = [choose(call("video_result", "{}")), answer("已读结果")]
    events(client.post(bot.url, data={"content": "解释视频分数"}))
    data = json.loads(bot.create.call_args.kwargs["messages"][-1]["content"])
    assert data["tasks"][0]["signal"]["score"] == 1.5
    assert "flower.mp4" not in str(data) and d3["job_id"] not in str(data)

    bot.create.side_effect = [choose(call("retry_video", "{}"))]
    assert events(client.post(bot.url, data={"content": "只是看进度"}))[-1]["type"] == "error"
    assert jobs.claim_video_job() is None
    bot.create.side_effect = [choose(call("retry_video", "{}"))]
    assert events(client.post(bot.url, data={"content": "重试上个视频"}))[-1]["type"] == "done"
    assert jobs.claim_video_job()["job_id"] == second["job_id"]
    assert jobs.claim_video_job() is None
    login("other30")
    assert client.get(url).json() == []


@pytest.mark.skipif(os.getenv("BIANYING_TEST_VIDEO") != "1", reason="需 Redis、FFmpeg 和两套视频权重")
def test_real_video_flow(client, chat, monkeypatch):
    """模拟云端选择，真实 FastAPI、Redis、MCP 子进程和 Worker。"""
    from app.services import video_jobs as jobs, video_worker as worker
    from app.services.short_memory import memory

    monkeypatch.setattr(memory, "config", settings.model_copy(update={"REDIS_ENABLED": False}))
    monkeypatch.setattr(settings, "REDIS_ENABLED", True)
    monkeypatch.setattr(settings, "DEFAULT_MODEL", "deepseek")
    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "mock")
    sdk = MagicMock()
    monkeypatch.setattr(llm, "OpenAI", sdk)
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    create.side_effect = [
        choose(call("submit_video", '{"detector":"d3"}')),
        choose(call("submit_video", '{"detector":"both"}')),
        choose(call("video_result", "{}")), answer("读取完成"),
    ]
    url = chat[2] + "/chat/assistant"
    for expected in ("新增 1 个，复用 0 个", "新增 1 个，复用 1 个"):
        with Path("samples/flower.mp4").open("rb") as stream:
            result = events(client.post(url, files={"file": ("flower.mp4", stream, "video/mp4")}))
        assert result[-1]["type"] == "done", result
        assert any(expected in p.get("text", "") for p in result)
    path = chat[2] + "/videos/latest"
    assert [t["status"] for t in client.get(path).json()] == ["queued", "queued"]
    monkeypatch.setattr(worker, "DATA_DIR", jobs.DATA_DIR)
    monkeypatch.setattr(worker, "VIDEO_DIR", jobs.VIDEO_DIR)

    class QueueEmpty(Exception):
        pass

    monkeypatch.setattr(worker, "sleep", MagicMock(side_effect=QueueEmpty))
    with pytest.raises(QueueEmpty):
        worker.run_worker()
    rows = client.get(path).json()
    assert [t["status"] for t in rows] == ["succeeded", "succeeded"], rows
    assert len(client.get(chat[2]).json()["reports"]) == 2
    assert events(client.post(url, data={"content": "解释结果"}))[-1]["type"] == "done"
    returned = json.loads(create.call_args.kwargs["messages"][-1]["content"])
    assert returned["tasks"] == rows
    assert not any(private in str(create.call_args_list)
                   for private in ("flower.mp4", "input_sha256", chat[0], chat[1], "attachment_id"))
