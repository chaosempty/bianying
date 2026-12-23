from typing import Literal

from openai import OpenAI

from app.core.config import settings
import json
from app.services.image_tool import IMAGE_TOOL, ImageTool


ModelChoice = Literal["qwen", "deepseek"]

def get_model_config(model: ModelChoice) -> dict:

    if model == "qwen":
        return {
            "api_key": settings.DASHSCOPE_API_KEY,
            "base_url": settings.DASHSCOPE_BASE_URL,
            "model_name": settings.QWEN_MODEL,
            "extra_body": {
                "enable_thinking": False,
            },
        }

    if model == "deepseek":
        return {
            "api_key": settings.DEEPSEEK_API_KEY,
            "base_url": settings.DEEPSEEK_BASE_URL,
            "model_name": settings.DEEPSEEK_MODEL,
            "extra_body": {
                "thinking": {
                    "type": "disabled",
                },
            },
        }

    raise ValueError("不支持的模型")

from time import perf_counter


def generate(
    model: ModelChoice,
    messages: list[dict],
    *,
    image_tool: ImageTool | None = None,
) -> dict:
    config = get_model_config(model)
    if not config["api_key"].strip():
        raise ValueError(f"尚未配置 {model} 的 API Key")

    started = perf_counter()
    history = list(messages)
    tokens = 0
    usage_known = True

    with OpenAI(
        api_key=config["api_key"],
        base_url=config["base_url"],
        timeout=settings.LLM_TIMEOUT,
        max_retries=settings.LLM_MAX_RETRIES,
    ) as client:
        # 最多两轮请求工具，第三轮只收最终回答。
        for step in range(3):
            options = {}
            if image_tool is not None and step < 2 and len(image_tool.results) < 2:
                options["tools"] = [IMAGE_TOOL]

            response = client.chat.completions.create(
                model=config["model_name"],
                messages=history,
                temperature=settings.LLM_TEMPERATURE,
                max_tokens=settings.LLM_MAX_TOKENS,
                stream=False,
                extra_body=config["extra_body"],
                **options,
            )
            if not response.choices:
                raise ValueError("大模型未返回结果")
            if response.usage:
                tokens += response.usage.total_tokens
            else:
                usage_known = False

            choice = response.choices[0]
            if choice.finish_reason == "length":
                raise ValueError("回复被截断，请调大 LLM_MAX_TOKENS")
            msg = choice.message

            if not msg.tool_calls:
                if image_tool is not None and not image_tool.results:
                    raise ValueError("本次未执行图片检测，请明确要求使用检测器")
                answer = (msg.content or "").strip()
                if not answer:
                    raise ValueError("大模型没有返回回答")
                return {
                    "model": config["model_name"],
                    "answer": answer,
                    "total_tokens": tokens if usage_known else None,
                    "latency_ms": round((perf_counter() - started) * 1000, 2),
                }

            if image_tool is None or "tools" not in options or len(msg.tool_calls) > 2:
                raise ValueError("工具调用超出允许范围")

            history.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [c.model_dump(exclude_none=True) for c in msg.tool_calls],
            })
            for call in msg.tool_calls:
                result = image_tool.run(call)
                history.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })

    raise ValueError("工具调用次数超限")


def stream_text(model: ModelChoice, messages: list[dict]):
    config = get_model_config(model)
    if not config["api_key"].strip():
        raise ValueError("缺少 API Key")

    with OpenAI(
        api_key=config["api_key"], base_url=config["base_url"],
        timeout=settings.LLM_TIMEOUT, max_retries=settings.LLM_MAX_RETRIES,
    ) as client:
        with client.chat.completions.create(
            model=config["model_name"], messages=messages, stream=True,
            temperature=settings.LLM_TEMPERATURE,
            max_tokens=settings.LLM_MAX_TOKENS,
            extra_body=config["extra_body"],
        ) as stream:
            finished = False
            for chunk in stream:
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                if choice.delta and choice.delta.content:
                    yield choice.delta.content
                if choice.finish_reason is not None:
                    finished = choice.finish_reason == "stop"
            if not finished:
                raise ValueError("模型输出未正常结束")
