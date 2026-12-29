import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from openai import (
    APIConnectionError,
    APIStatusError,
    AuthenticationError,
    RateLimitError,
)
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.core.config import settings
from app.core.telemetry import record
from app.core.limits import reserve
from app.routers.auth import CurrentUser
from app.services import conversations, memory_forget, proactive_memory
from app.services.memory_items import MemoryConflict
from app.services.llm import ModelChoice, configured_model, generate, stream_text
from app.agents.context_builder import ContextBuilder, LEGACY_IMAGE, collect_reports, d3_reports

from app.services.image_tool import ImageTool
from app.services.short_memory import memory

from app.agents import chat_graph
from app.agents.knowledge_client import Condition
from app.agents.research import run_research, stream_research, workflow

from app.core.context import AgentContext
from app.services import attachment_service, chat_video


router = APIRouter(
    prefix="/conversations",
    tags=["会话管理"],
)


class ConversationCreate(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True
    )

    title: str = Field(
        min_length=1,
        max_length=80,
    )


class ChatRequest(BaseModel):
    research_condition: Condition | None = None

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    model: ModelChoice = Field(default_factory=configured_model)
    content: str = Field(
        min_length=1,
        max_length=1000,
    )


@router.post("", status_code=201)
def create(
    data: ConversationCreate,
    user_id: CurrentUser,
):
    return conversations.create_conversation(
        user_id,
        data.title,
    )


@router.get("")
def history(user_id: CurrentUser):
    return conversations.list_conversations(
        user_id
    )


@router.get("/{conversation_id}")
def detail(
    conversation_id: str,
    user_id: CurrentUser,
):
    result = conversations.get_conversation(
        conversation_id,
        user_id,
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="会话不存在",
        )

    return result


@router.put("/{conversation_id}/reports/{report_id}")
def attach(
    conversation_id: str,
    report_id: str,
    user_id: CurrentUser,
):
    success = conversations.bind_report(
        conversation_id,
        report_id,
        user_id,
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail="会话或报告不存在",
        )

    return {
        "conversation_id": conversation_id,
        "report_id": report_id,
    }


def legacy_messages(session, user_id, conversation_id, question, *, image=False):
    context = ContextBuilder.load(session, user_id, conversation_id, question, attachment=image)
    reports = [] if image else collect_reports(session, user_id)
    messages, _ = context.build(LEGACY_IMAGE if image else "", reports=reports)
    return messages



@router.post("/{conversation_id}/chat")
def chat(conversation_id: str, data: ChatRequest, user_id: CurrentUser, tasks: BackgroundTasks):
    return run_chat(conversation_id, data, user_id, tasks=tasks)


@router.post("/{conversation_id}/chat/image")
def chat_image(
    conversation_id: str,
    user_id: CurrentUser,
    file: UploadFile,
    content: Annotated[str, Form(min_length=1, max_length=1000)],
    model: Annotated[ModelChoice, Form()] = settings.DEFAULT_MODEL,
):
    if not content.strip():
        raise HTTPException(422, "问题不能为空")
    data = ChatRequest(content=content, model=model)
    return run_chat(conversation_id, data, user_id, ImageTool(file))




def commit_answer(conversation_id, user_id, session, question, answer,
                  *, sources=None, image_reports=None, followup=None):
    new_id = conversations.save_turn(
        conversation_id, user_id, question, answer, session["last_id"],
        sources=sources, image_reports=image_reports, followup=followup,
    )
    if new_id is None:
        raise HTTPException(409, "会话已有新消息，请刷新后重试")

    # 仅在 SQLite 提交成功后更新短期记忆，引用只保留在历史记录中。
    if session["memory_source"] not in {"offline", "disabled"}:
        recent = session["messages"] + [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        memory.write_window(user_id, conversation_id, new_id, recent)
    record("answer_saved")
    return new_id


def run_chat(
    conversation_id: str,
    data: ChatRequest,
    user_id: str,
    image_tool: ImageTool | None = None,
    tasks: BackgroundTasks | None = None,
):

    session = conversations.get_chat_context(conversation_id, user_id)
    if session is None:
        raise HTTPException(404, "会话不存在")

    revision = None
    if data.research_condition is not None:
        reports = d3_reports(session, user_id)
    else:
        if image_tool is None:
            revision = proactive_memory.revision_for(user_id, data.content)
        messages = legacy_messages(session, user_id, conversation_id, data.content,
                                   image=image_tool is not None)

    try:
        if data.research_condition is not None:
            result = run_research(data.model, reports, data.research_condition, data.content)
        else:
            result = generate(data.model, messages, image_tool=image_tool)


    except AuthenticationError:
        raise HTTPException(
            status_code=503,
            detail="大模型鉴权失败，请检查.env中的API Key",
        ) from None

    except RateLimitError:
        raise HTTPException(
            status_code=429,
            detail="模型请求频率过高，请稍后重试",
        ) from None

    except APIConnectionError:
        raise HTTPException(
            status_code=503,
            detail="无法连接大模型服务",
        ) from None

    except APIStatusError:
        raise HTTPException(
            status_code=502,
            detail="大模型服务返回异常",
        ) from None

    except ValueError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from None

    new_id = commit_answer(
        conversation_id, user_id, session, data.content, result["answer"],
        sources=result.get("sources"),
        image_reports=image_tool.reports if image_tool is not None else None,
    )

    if revision is not None and tasks is not None:
        result["memory_pending"] = proactive_memory.schedule(
            tasks, user_id, revision, new_id, data.content, data.model,
        )
    if image_tool is not None:
        result["detections"] = conversations.image_summary(image_tool.reports)
    return result


def encode_event(kind, **payload):
    data = json.dumps({"type": kind, **payload}, ensure_ascii=False)
    return f"data: {data}\n\n"


@router.post("/{conversation_id}/chat/stream")
def chat_stream(
    conversation_id: str,
    data: ChatRequest,
    user_id: CurrentUser,
    request: Request,
    tasks: BackgroundTasks,
):
    return _chat_response(conversation_id, data, user_id, request, tasks)


@router.get("/{conversation_id}/videos/latest")
def latest_video(conversation_id: str, user_id: CurrentUser):
    batch = chat_video.latest_batch(user_id, conversation_id)
    return chat_video.snapshot(user_id, conversation_id, batch, result=True) if batch else []


class ForgetDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=40, max_length=64)
    accept: StrictBool


@router.post("/{conversation_id}/memory/decision")
def decide_forget(conversation_id: str, data: ForgetDecision, user_id: CurrentUser):
    try:
        deleted = memory_forget.decide(user_id, conversation_id, data.token, data.accept)
    except MemoryConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"deleted": deleted}


@router.post("/{conversation_id}/chat/assistant")
def chat_assistant(
    conversation_id: str,
    user_id: CurrentUser,
    request: Request,
    tasks: BackgroundTasks,
    content: Annotated[str, Form(max_length=1000)] = "",
    model: Annotated[ModelChoice | None, Form()] = None,
    file: UploadFile | None = None,
):
    fallback = "请检测这张图片并解释结果。"
    if file is not None:
        ext = Path(file.filename or "").suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".mp4"}:
            raise HTTPException(415, "对话支持 JPG、PNG 和 MP4")
        if ext == ".mp4":
            fallback = "请用 D3 检测这个视频。"
    elif not content.strip():
        raise HTTPException(422, "请输入问题或上传附件")
    data = ChatRequest(content=content.strip() or fallback, model=model or configured_model())
    return _chat_response(
        conversation_id, data, user_id, request, tasks,
        automatic=True, upload=file,
    )


def _chat_response(conversation_id, data, user_id, request, tasks, *, automatic=False, upload=None):
    session = conversations.get_chat_context(conversation_id, user_id)
    if session is None:
        raise HTTPException(404, "会话不存在")

    reserve(user_id, conversation_id, request.headers.get("idempotency-key"))
    review = (memory_forget.preview(user_id, conversation_id, data.content)
              if automatic and upload is None else None)

    ctx = AgentContext(user_id, conversation_id, request.state.request_id)
    if upload is not None:
        if Path(upload.filename or "").suffix.lower() == ".mp4":
            ctx = chat_video.save_video(ctx, upload)
        else:
            ctx = attachment_service.save_image(ctx, upload)
    elif automatic and review is None:
        batch = chat_video.latest_batch(user_id, conversation_id)
        retry = data.content.strip() == "重试上个视频"
        if retry and batch is None:
            raise HTTPException(409, "本会话没有视频任务")
        ctx = replace(ctx, video_batch=batch, retry_allowed=retry)
    request.state.stream_result = "incomplete"

    def event(kind, **payload):
        if kind in {"done", "error"}:
            request.state.stream_result = kind
        return encode_event(kind, **payload)

    def events():
        try:
            parts = []
            sources = []
            if review is not None:
                # 删除请求不进入历史，避免后续被当成对话背景或重新提取。
                yield event("done", memory_review=review, sources=[])
                return
            pending = {}
            revision = None
            extra = {}
            if automatic or data.research_condition is not None:
                if automatic:
                    turn = chat_graph.Turn(ctx, session, data.content, data.model, pending)
                    packets = chat_graph.stream_turn(turn)
                else:
                    packets = stream_research(workflow, {
                        "model": data.model, "question": data.content,
                        "condition": data.research_condition, "reports": d3_reports(session, user_id),
                    })
                for packet in packets:
                    kind = packet["type"]
                    if kind == "sources":
                        sources = packet["items"]
                    elif kind == "metrics":
                        extra["agent"] = {k: v for k, v in packet.items() if k != "type"}
                    elif kind in {"status", "delta"}:
                        if kind == "delta":
                            parts.append(packet["text"])
                        yield event(kind, **{k: v for k, v in packet.items() if k != "type"})
                if automatic:
                    revision = turn.revision
            else:
                revision = proactive_memory.revision_for(user_id, data.content)
                yield event("status", text="正在读取报告和对话记忆")
                messages = legacy_messages(session, user_id, conversation_id, data.content)
                yield event("status", text="正在生成回答")
                for text in stream_text(data.model, messages):
                    parts.append(text)
                    yield event("delta", text=text)

            answer = "".join(parts)
            if not answer.strip():
                raise ValueError("空回答")
            new_id = commit_answer(
                conversation_id, user_id, session, data.content, answer, sources=sources,
                image_reports=pending or None,
                followup=(ctx.request_id, data.model) if ctx.is_video else None,
            )
            if pending:
                extra["detections"] = conversations.image_summary(pending)
            if revision is not None:
                extra["memory_pending"] = proactive_memory.schedule(
                    tasks, user_id, revision, new_id, data.content, data.model,
                )
            yield event("done", message_id=new_id, sources=sources, **extra)
        except HTTPException as exc:
            yield event("error", text=exc.detail)
        except AuthenticationError:
            yield event("error", text="模型鉴权失败，请检查后端 API Key")
        except RateLimitError:
            yield event("error", text="模型请求过于频繁，请稍后重试")
        except APIConnectionError:
            yield event("error", text="无法连接模型服务，请稍后重试")
        except ValueError as exc:
            reason = str(exc)
            if reason not in {"缺少 API Key", "模型输出未正常结束", "研究结果不完整", "空回答",
                              "工具调用超出允许范围", "工具调用标识无效"}:
                reason = "生成失败，请检查模型配置"
            yield event("error", text=reason)
        except Exception as exc:
            logging.getLogger(__name__).warning("聊天流异常 %s", type(exc).__name__)
            yield event("error", text="未确认本轮完成，请刷新核对历史后重试")

    return StreamingResponse(
        events(), media_type="text/event-stream", background=tasks,
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


class CancelFlow(BaseModel):
    confirmed: StrictBool


@router.get("/{conversation_id}/videos/insights")
def video_insights(conversation_id: str, user_id: CurrentUser):
    from app.services import video_followup
    return video_followup.list_flows(user_id, conversation_id)


@router.post("/{conversation_id}/videos/insights/{message_id}/cancel")
def cancel_insight(conversation_id: str, message_id: int, data: CancelFlow, user_id: CurrentUser):
    from app.services import video_followup
    if not data.confirmed:
        raise HTTPException(422, "需要明确确认")
    if not video_followup.cancel(user_id, conversation_id, message_id):
        raise HTTPException(409, "计划不可取消，可能已经开始、过期或不属于当前会话")
    return {"cancelled": True}
