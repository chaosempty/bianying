from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.detectors.aigvdet import SAMPLE_FPS as AIGVDET_FPS
from app.detectors.aigvdet import detect_video as detect_with_aigvdet
from app.detectors.d3 import SAMPLE_FPS as D3_FPS
from app.detectors.d3 import detect_video as detect_with_d3
from app.services.report_review import file_meta

VideoModel = Literal["d3", "aigvdet"]


class VideoDetectionResult(BaseModel):
    filename: str
    model: str
    encoder: str
    raw_score: float = Field(ge=0)
    score_direction: Literal["lower_more_synthetic", "higher_more_synthetic"]
    sampled_frames: int
    first_sample_seconds: float = 0.0
    last_sample_seconds: float
    rgb_score: float | None = None
    optical_flow_score: float | None = None
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile: str



def run_video_detection(
    video_path: Path,
    filename: str,
    model: VideoModel,
) -> VideoDetectionResult:
    if model == "aigvdet":
        rgb_score, flow_score, frame_count = detect_with_aigvdet(video_path)
        return VideoDetectionResult(
            filename=filename,
            model="AIGVDet",
            **file_meta(video_path, "AIGVDet"),
            encoder="ResNet-50",
            raw_score=(rgb_score + flow_score) / 2,
            score_direction="higher_more_synthetic",
            sampled_frames=frame_count,
            last_sample_seconds=(frame_count - 1) / AIGVDET_FPS,
            rgb_score=rgb_score,
            optical_flow_score=flow_score,
        )

    score, frame_count = detect_with_d3(video_path)
    return VideoDetectionResult(
        filename=filename,
        model="D3",
        **file_meta(video_path, "D3"),
        encoder="ResNet-18",
        raw_score=score,
        score_direction="lower_more_synthetic",
        sampled_frames=frame_count,
        last_sample_seconds=(frame_count - 1) / D3_FPS,
    )