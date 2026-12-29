"""保留提示动作与权限策略。媒体工具的 Schema 只从 MCP 发现。"""
import json
import logging

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from app.tools import mcp_adapter, media_client


logger = logging.getLogger(__name__)
ASK = {"type": "function", "function": {
    "name": "request_image",
    "description": "用户要检测新图片但没有提供附件时，请用户上传。",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}}


def _discover(fetch, allowed):
    try:
        items = []
        for schema in fetch():
            fn = schema["function"]
            if fn["name"] not in allowed:
                continue
            params = {**fn["parameters"], "additionalProperties": False}
            Draft202012Validator.check_schema(params)
            items.append({"type": "function", "function": {**fn, "parameters": params}})
        return items
    except Exception as exc:
        logger.warning("MCP 发现失败 %s", type(exc).__name__)
        return []


def available_tools(has_image: bool, *, video=False, has_jobs=False, retry=False) -> list[dict]:
    if video or retry:
        name = "submit_video" if video else "retry_video"
        items = _discover(media_client.get_media_tools, {name})
        if not items:
            raise HTTPException(503, "视频工具暂不可用")
        return items
    if has_image:
        items = _discover(media_client.get_media_tools, {"detect_image"})
        if not items:
            raise HTTPException(503, "图片检测工具暂不可用")
        return items

    allowed = {"read_reports", "compare_reports"}
    if has_jobs:
        allowed.update({"video_status", "video_result"})
    reports = _discover(media_client.get_media_tools, allowed)
    rules = _discover(mcp_adapter.get_mcp_tools, {"get_score_rule"})
    return [*reports, ASK, *rules]


def validate_calls(calls: list[dict], tools: list[dict]) -> list[tuple[dict, dict]]:
    """按本轮实际给模型的清单校验整批调用，全部合法后才允许执行。"""
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    batch = []
    for call in calls:
        fn = call["function"]
        if fn["name"] not in schemas:
            raise HTTPException(502, "模型请求了本轮不可用的工具")
        try:
            args = json.loads(fn["arguments"] or "{}")
            Draft202012Validator(schemas[fn["name"]]).validate(args)
        except (json.JSONDecodeError, ValidationError, TypeError):
            raise HTTPException(502, "工具参数校验失败，请重新描述需求") from None
        batch.append((call, args))
    return batch
