"""只记录服务端标识、阶段、枚举及数值，不收集模型输入输出。"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
from time import perf_counter, time

from app.core.config import settings

trace_id = ContextVar("request_id", default=None)
phase = ContextVar("phase", default="chat")
logger = logging.getLogger("bianying.metrics")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.propagate = False


@contextmanager
def trace(request_id, stage):
    request = trace_id.set(request_id)
    scope = phase.set(stage)
    try:
        yield
    finally:
        phase.reset(scope)
        trace_id.reset(request)


def record(event, *, started=None, status="ok", name=None, **numbers):
    if not trace_id.get():
        return
    data = {
        "request_id": trace_id.get(), "time_ms": int(time() * 1000),
        "phase": phase.get(), "event": event, "status": status,
    }
    if started is not None:
        data["elapsed_ms"] = round((perf_counter() - started) * 1000, 2)
    if name:
        data["name"] = name
    for k, v in numbers.items():
        if v is None or type(v) in (float, int):
            data[k] = v
    logger.info(json.dumps(data, separators=(",", ":")))


@contextmanager
def span(event, name=None):
    start = perf_counter()
    try:
        yield
    except BaseException:
        record(event, name=name, started=start, status="error")
        raise
    else:
        record(event, name=name, started=start)


def usage_stats(model, usage):
    def count(key):
        n = getattr(usage, key, None)
        return n if type(n) is int and n >= 0 else None

    inp, out = count("prompt_tokens"), count("completion_tokens")
    total = count("total_tokens")
    cost = None
    if inp is not None and out is not None:
        if total is None:
            total = inp + out
        buy = getattr(settings, model.upper() + "_INPUT_CNY_PER_M")
        sell = getattr(settings, model.upper() + "_OUTPUT_CNY_PER_M")
        if buy is not None and sell is not None:
            cost = round((inp * buy + out * sell) / 1_000_000, 10)
    return dict(input_tokens=inp, output_tokens=out, total_tokens=total, estimated_cny=cost)


@contextmanager
def model_call(model):
    """网络失败、用户中断或供应商缺少 usage 时，保留调用次数并明确用量未知。"""
    started = perf_counter()
    result = {}
    status = "error"
    try:
        yield result
        status = "ok"
    finally:
        record("llm", name=model, started=started, status=status,
               **usage_stats(model, result.get("usage")))
