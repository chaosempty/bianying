"""每个 stdio 执行会话绑定一份 AgentContext。发现工具时没有用户授权。"""
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException
from mcp.server.fastmcp import FastMCP

from app.core.context import AgentContext
from app.services import chat_video
from app.services import video_jobs as jobs
from app.services.report_review import review
from app.services.reports import get_report
from app.tools.media_grant import consume


def recent_reports(ctx):
    with jobs.database() as db:
        refs = db.execute("""
            SELECT cr.report_id
            FROM conversation_reports cr
            JOIN conversations c ON c.conversation_id = cr.conversation_id
            WHERE c.conversation_id = ? AND c.user_id = ?
            ORDER BY cr.rowid DESC LIMIT 2
        """, (ctx.conversation_id, ctx.user_id)).fetchall()
    rows = [get_report(r["report_id"], ctx.user_id) for r in refs]
    return [r for r in rows if r is not None]


def build_server(ctx: AgentContext | None):
    server = FastMCP("bianying-media")
    image = None
    if ctx is not None and ctx.attachment_id and not ctx.is_video:
        # Windows 下在启动 stdio 事件循环前加载视觉依赖。
        from app.services.image_tool import ImageTool
        image = ImageTool(ctx)

    @server.tool()
    def detect_image(detector: Literal["cnn_detection", "universal_fake_detect", "both"]) -> dict[str, Any]:
        """检查本轮图片。默认 cnn_detection，指定 UniversalFakeDetect 时选 universal_fake_detect，要求双模型时选 both。"""
        if image is None:
            return {"error": "denied"}
        keys = ("cnn_detection", "universal_fake_detect") if detector == "both" else (detector,)
        try:
            signals = [image.detect(key) for key in keys]
        except HTTPException as exc:
            return {"error": "timeout" if exc.status_code == 504 else "failed"}
        return {"public": {"detections": signals}, "reports": image.reports}

    @server.tool()
    def read_reports(scope: Literal["latest", "recent"] = "latest") -> dict[str, Any]:
        """追问刚才的检测用 latest，查看最近两份用 recent，无需重新推理。"""
        if ctx is None or ctx.attachment_id:
            return {"error": "denied"}
        rows = recent_reports(ctx)
        if scope == "latest" and len(rows) == 2:
            digest = rows[0]["result"].get("input_sha256")
            if not digest or digest != rows[1]["result"].get("input_sha256"):
                rows = rows[:1]
        if not rows:
            return {"public": {"error": "本会话没有可用报告，请上传图片或关联报告。"}}
        return {"public": review(rows)}

    @server.tool()
    def compare_reports() -> dict[str, Any]:
        """对照当前会话最近两份报告。只有同一输入的不同模型才可能给出一致或分歧。"""
        if ctx is None or ctx.attachment_id:
            return {"error": "denied"}
        rows = recent_reports(ctx)
        if len(rows) != 2:
            return {"public": {"relation": "insufficient", "reason": "当前会话不足两份报告。"}}
        return {"public": review(rows)}

    @server.tool()
    def submit_video(detector: Literal["d3", "aigvdet", "both"] = "d3") -> dict[str, Any]:
        """把本轮视频排队。默认 d3，要求双模型时选 both。"""
        if ctx is None or not ctx.is_video or not ctx.attachment_id:
            return {"error": "denied"}
        return {"public": chat_video.submit(ctx, detector)}

    @server.tool()
    def video_status() -> dict[str, Any]:
        """用户询问本会话最近视频的处理进度。"""
        return chat_video.query(ctx, "status") if ctx else {"error": "denied"}

    @server.tool()
    def video_result() -> dict[str, Any]:
        """解释最近一批视频任务的已完成结果。未完成时只说明状态。"""
        return chat_video.query(ctx, "result") if ctx else {"error": "denied"}

    @server.tool()
    def retry_video() -> dict[str, Any]:
        """用户明确要求重试时，仅将最近一批失败且未达上限的任务重新排队。"""
        return chat_video.query(ctx, "retry") if ctx else {"error": "denied"}

    return server


if __name__ == "__main__":
    ticket = os.environ.pop("BIANYING_MEDIA_TICKET", "")
    context = None
    if ticket:
        jobs.DATA_DIR = Path(os.environ.pop("BIANYING_MEDIA_DATA"))
        jobs.VIDEO_DIR = jobs.DATA_DIR / "videos"
        try:
            context = consume(ticket)
        except PermissionError:
            raise SystemExit("媒体授权失效，请重新发起请求") from None
    build_server(context).run(transport="stdio")
