import json
import logging
from time import perf_counter
from uuid import uuid4
from app.core.telemetry import trace_id


log = logging.getLogger("bianying.http")
log.setLevel(logging.INFO)
if not log.handlers:
    log.addHandler(logging.StreamHandler())
log.propagate = False


class RequestAudit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        state = scope.setdefault("state", {})
        request_id = uuid4().hex
        state["request_id"] = request_id
        token = trace_id.set(request_id)
        start = perf_counter()
        first = None
        status = None
        end = None
        error_type = None

        async def send_with_id(message):
            nonlocal status, end, first
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append(
                    (b"x-request-id", request_id.encode("ascii"))
                )
            await send(message)
            if message["type"] == "http.response.body" and first is None and message.get("body"):
                first = perf_counter()
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                end = perf_counter()

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            trace_id.reset(token)
            route = getattr(scope.get("route"), "path", "unmatched")
            log.info(json.dumps({
                "request_id": request_id,
                "method": scope["method"],
                "route": route,
                "status": status,
                "body_complete": end is not None,
                "first_body_ms": round((first - start) * 1000, 2) if first else None,
                "elapsed_ms": round(((end or perf_counter()) - start) * 1000, 2),
                "stream_result": state.get("stream_result"),
                "error_type": error_type,
            }, ensure_ascii=False))
