from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, UploadFile

from app.routers.auth import CurrentUser
from app.services.image_detection import ImageModel, ImagePrediction, predict_image
from app.services.reports import save_image_report
from app.services.video_detection import VideoModel
from app.services.video_jobs import enqueue_video, get_video_job, retry_video_job

router = APIRouter(prefix="/detect", tags=["检测"])


class ImageDetectionResult(ImagePrediction):
    report_id: str


@router.post("/image", response_model=ImageDetectionResult)
def analyse_image(
    user_id: CurrentUser,
    file: UploadFile,
    model: Annotated[ImageModel, Form()] = "cnn_detection",
) -> ImageDetectionResult:
    data = predict_image(file, model).model_dump()
    report_id = save_image_report(data, user_id)
    return ImageDetectionResult(report_id=report_id, **data)



@router.post("/video", status_code=202)
def submit_video(
    user_id: CurrentUser,
    file: UploadFile,
    model: Annotated[VideoModel, Form()] = "d3",
):
    filename = file.filename or ""
    if Path(filename).suffix.lower() != ".mp4":
        raise HTTPException(status_code=415, detail="只支持 MP4 视频")
    if file.size is not None and file.size > 100 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="视频文件不能超过 100 MiB")

    job_id = enqueue_video(
    file.file,
    filename,
    model,
    user_id,
)
    return {"job_id": job_id, "status": "queued"}

@router.get("/video/jobs/{job_id}")
def read_video_job(
    job_id: str,
    user_id: CurrentUser,
):
    job = get_video_job(job_id, user_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="视频任务不存在",
        )

    if job["status"] == "succeeded" and job["result"] is not None:
        job["report_id"] = "video-" + job_id
    else:
        job["report_id"] = None

    return job


@router.post(
    "/video/jobs/{job_id}/retry",
    status_code=202,
)
def retry_job(
    job_id: str,
    user_id: CurrentUser,
):
    if get_video_job(job_id, user_id) is None:
        raise HTTPException(
            status_code=404,
            detail="视频任务不存在",
        )

    if not retry_video_job(job_id, user_id):
        raise HTTPException(
            status_code=409,
            detail="任务状态不允许重试或已达到次数上限",
        )

    return {
        "job_id": job_id,
        "status": "queued",
    }
