"""自动聊天的单轮状态图。权限、附件和待写入的完整报告仅留在请求上下文。"""
from dataclasses import dataclass, field
import re
from typing import TypedDict

from fastapi import HTTPException
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.agents import assistant, research
from app.agents.context_builder import ContextBuilder, d3_reports
from app.agents.research_intent import select_research
from app.core.config import settings
from app.core.context import AgentContext
from app.services import proactive_memory
from app.services.reports import get_report
from app.tools.registry import available_tools


@dataclass
class Turn:
    ctx: AgentContext
    session: dict
    question: str
    model: str
    pending: dict = field(default_factory=dict)
    revision: int | None = None
    builder: ContextBuilder | None = None


class State(TypedDict, total=False):
    condition: str | None
    clarification: str
    tools: list[dict]
    calls: list[dict]
    tail: list[dict]
    rounds: int
    tool_count: int
    budgets: list[dict]
    done: bool


def route(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    if turn.ctx.attachment_id or turn.ctx.retry_allowed:
        return {"condition": None, "clarification": ""}
    condition, clarification = select_research(turn.question)
    if not condition and not clarification and re.fullmatch(
        r"(?:请)?把上(?:一次|次)的(?:结果|报告)(?:拿来|拿出来)?(?:比|比较|对比)(?:一下)?[。？！]?",
        turn.question.strip(),
    ):
        refs = turn.session["reports"][-2:]
        if not refs:
            clarification = "本会话还没有报告。请上传素材或关联已有报告。"
        elif len(refs) == 2:
            rows = [get_report(ref["report_id"], turn.ctx.user_id) for ref in refs]
            hashes = {r["result"].get("input_sha256") for r in rows if r}
            if not all(rows) or len(hashes) != 1 or not all(hashes):
                clarification = "最近两份报告无法确认来自同一素材。你要解读最新一份，还是对照两份的检测方法？"
    return {"condition": condition, "clarification": clarification}


def branch(state):
    if state["clarification"]:
        return "clarify"
    return "research" if state["condition"] else "prepare"


def clarify(state: State, runtime: Runtime[Turn]):
    runtime.stream_writer({"type": "delta", "text": state["clarification"]})
    return {"done": True}


def study(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    ctx = turn.ctx
    context = ContextBuilder.load(turn.session, ctx.user_id, ctx.conversation_id,
                                  turn.question, research=True)
    inputs = {
        "model": turn.model, "condition": state["condition"], "question": turn.question,
        "reports": d3_reports(turn.session, ctx.user_id),
        "preferences": context.preferences, "profile": context.profile,
    }
    for packet in research.stream_research(research.workflow, inputs):
        runtime.stream_writer(packet)
    return {"done": True}


def prepare(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    ctx = turn.ctx
    runtime.stream_writer({"type": "status", "text": "正在选择工具"})
    if not ctx.attachment_id and not ctx.retry_allowed:
        turn.revision = proactive_memory.revision_for(ctx.user_id, turn.question)
    turn.builder = ContextBuilder.load(turn.session, ctx.user_id, ctx.conversation_id,
                                       turn.question, attachment=bool(ctx.attachment_id))
    tools = available_tools(
        bool(ctx.attachment_id) and not ctx.is_video, video=ctx.is_video,
        has_jobs=ctx.video_batch is not None, retry=ctx.retry_allowed,
    )
    return {"tools": tools, "tail": [], "budgets": []}


def model_step(state: State, runtime: Runtime[Turn]):
    turn = runtime.context
    ctx = turn.ctx
    tools = state["tools"]
    require_tool = bool(ctx.attachment_id or ctx.retry_allowed) and not state["rounds"]

    def emit(kind, **payload):
        runtime.stream_writer({"type": kind, **payload})

    if state["rounds"]:
        emit("status", text="正在解读工具结果")
    messages, usage = turn.builder.build(assistant.rules(ctx), tools=tools, tail=state["tail"])
    if usage["before"] > usage["input"]:
        emit("status", text="已压缩历史，保留本轮问题和工具依据")
    text, calls = assistant.respond(turn.model, messages, tools, emit, require_tool=require_tool)
    update = {"budgets": [*state["budgets"], usage], "calls": calls}
    if not calls:
        if require_tool:
            if ctx.is_video or ctx.retry_allowed:
                raise HTTPException(502, "模型没有调用视频工具，本次未提交")
            raise HTTPException(502, "没有生成检测报告，请明确要求检测后重试")
        return {**update, "done": True}

    if not tools or state["rounds"] >= settings.AGENT_MAX_TOOL_ROUNDS or len(calls) > 2:
        raise ValueError("工具调用超出允许范围")
    if text and not require_tool:
        emit("delta", text="\n\n")
    request = {"role": "assistant", "content": text, "tool_calls": calls}
    return {**update, "tail": [*state["tail"], request]}


def execute(state: State, runtime: Runtime[Turn]):
    turn = runtime.context

    def emit(kind, **payload):
        runtime.stream_writer({"type": kind, **payload})

    replies, final = assistant.execute(
        turn.ctx, state["calls"], state["tools"], turn.pending, emit,
    )
    rounds = state["rounds"] + 1
    count = state["tool_count"] + len(state["calls"])
    if final:
        emit("delta", text=final)
        return {"done": True, "rounds": rounds, "tool_count": count}

    # 读报告后可以再查分数规则。图片只检测一批，提交与重试直接结束。
    used = {call["function"]["name"] for call in state["calls"]}
    tools = []
    if rounds < settings.AGENT_MAX_TOOL_ROUNDS and not turn.ctx.attachment_id and used != {"get_score_rule"}:
        tools = [t for t in state["tools"] if t["function"]["name"] not in used | {"request_image"}]
    return {
        "rounds": rounds, "tool_count": count, "tools": tools,
        "tail": [*state["tail"], *replies], "calls": [],
    }


builder = StateGraph(State, context_schema=Turn)
builder.add_node("route", route)
builder.add_node("clarify", clarify)
builder.add_node("research", study)
builder.add_node("prepare", prepare)
builder.add_node("model", model_step)
builder.add_node("tools", execute)
builder.add_edge(START, "route")
builder.add_conditional_edges("route", branch, ["clarify", "research", "prepare"])
builder.add_edge("research", END)
builder.add_edge("clarify", END)
builder.add_edge("prepare", "model")
builder.add_conditional_edges("model", lambda s: END if s["done"] else "tools", [END, "tools"])
builder.add_conditional_edges("tools", lambda s: END if s["done"] else "model", [END, "model"])

checkpoints = InMemorySaver()
graph = builder.compile(checkpointer=checkpoints)


def stream_turn(turn: Turn):
    # 服务端生成请求 ID，每次运行独立。只允许结束状态交给外层做一次事务提交。
    thread = turn.ctx.request_id
    config = {"configurable": {"thread_id": thread},
              "recursion_limit": 5 + 2 * settings.AGENT_MAX_TOOL_ROUNDS}
    try:
        yield from graph.stream(
            {"rounds": 0, "tool_count": 0, "done": False}, config=config,
            context=turn, stream_mode="custom", version="v1",
        )
        snapshot = graph.get_state(config)
        state = snapshot.values
        if snapshot.next or not state.get("done"):
            raise HTTPException(502, "本轮对话未完成")
        yield {"type": "metrics", "rounds": state["rounds"], "tool_count": state["tool_count"],
               "budgets": state.get("budgets", [])}
    finally:
        checkpoints.delete_thread(thread)
