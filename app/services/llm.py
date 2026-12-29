import json
from time import perf_counter
from typing import Literal

from openai import OpenAI

from app.core.config import settings
from app.core.telemetry import model_call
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


def configured_model() -> ModelChoice:
    default = settings.DEFAULT_MODEL
    other = "deepseek" if default == "qwen" else "qwen"
    if not get_model_config(default)["api_key"].strip() and get_model_config(other)["api_key"].strip():
        return other
    return default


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

            if image_tool is not None:
                # 兼容旧的图片接口，后续请求也要算上整组工具及返回数据。
                from app.agents.context_builder import estimate_tokens, input_limit
                if estimate_tokens(history, options.get("tools", [])) > input_limit():
                    raise ValueError("图片工具证据超出上下文预算")

            with model_call(model) as call_metrics:
                response = client.chat.completions.create(
                    model=config["model_name"],
                    messages=history,
                    temperature=settings.LLM_TEMPERATURE,
                    max_tokens=settings.LLM_MAX_TOKENS,
                    stream=False,
                    extra_body=config["extra_body"],
                    **options,
                )
                call_metrics["usage"] = response.usage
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


def stream_text(model: ModelChoice, messages: list[dict], *, tools=None):
    config = get_model_config(model)
    if not config["api_key"].strip():
        raise ValueError("缺少 API Key")

    with OpenAI(
        api_key=config["api_key"], base_url=config["base_url"],
        timeout=settings.LLM_TIMEOUT, max_retries=settings.LLM_MAX_RETRIES,
    ) as client:
        with model_call(model) as call_metrics, client.chat.completions.create(
            model=config["model_name"], messages=messages, stream=True,
            stream_options={"include_usage": True},
            **({"tools": tools} if tools else {}),
            temperature=settings.LLM_TEMPERATURE,
            max_tokens=settings.LLM_MAX_TOKENS,
            extra_body=config["extra_body"],
        ) as stream:
            finish = None
            calls = {}
            for chunk in stream:
                if getattr(chunk, "usage", None) is not None:
                    call_metrics["usage"] = chunk.usage
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                # 同一工具的 JSON 参数可能分散在多个流式分片中。
                for part in getattr(choice.delta, "tool_calls", None) or []:
                    if not tools or part.index not in (0, 1) or part.type not in (None, "function"):
                        raise ValueError("工具调用超出允许范围")
                    call = calls.setdefault(part.index, {
                        "id": "", "type": "function", "function": {"name": "", "arguments": ""},
                    })
                    if part.id:
                        call["id"] = part.id
                    if part.function:
                        call["function"]["name"] += part.function.name or ""
                        call["function"]["arguments"] += part.function.arguments or ""
                if choice.delta and choice.delta.content:
                    yield choice.delta.content
                if choice.finish_reason is not None:
                    finish = choice.finish_reason
            if finish == "tool_calls" and calls:
                ordered = [calls[i] for i in sorted(calls)]
                ids = [call["id"] for call in ordered]
                if not all(ids) or len(set(ids)) != len(ids):
                    raise ValueError("工具调用标识无效")
                return ordered
            if finish != "stop" or calls:
                raise ValueError("模型输出未正常结束")
            return []
