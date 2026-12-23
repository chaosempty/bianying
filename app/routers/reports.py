from fastapi import APIRouter, HTTPException, Query

from app.routers.auth import CurrentUser
from app.services.reports import get_report, list_reports

from pydantic import BaseModel, ConfigDict, Field
from app.services.report_review import review


router = APIRouter(
    prefix="/reports",
    tags=["检测报告"],
)


@router.get("")
def read_reports(
    user_id: CurrentUser,
    limit: int = Query(default=20, ge=1, le=100),
):
    return list_reports(limit, user_id)

class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_ids: list[str] = Field(min_length=1, max_length=2)


@router.post("/compare")
def compare_reports(data: CompareRequest, user_id: CurrentUser):
    if len(set(data.report_ids)) != len(data.report_ids):
        raise HTTPException(422, "请不要重复选择同一份报告")

    reports = []
    for report_id in data.report_ids:
        report = get_report(report_id, user_id)
        if report is None:
            raise HTTPException(404, "报告不存在")
        reports.append(report)
    return review(reports)

@router.get("/{report_id}")
def read_report(
    report_id: str,
    user_id: CurrentUser,
):
    report = get_report(report_id, user_id)

    if report is None:
        raise HTTPException(
            status_code=404,
            detail="报告不存在",
        )

    return report