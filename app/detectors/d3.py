from pathlib import Path

import torch
from torchvision.models import resnet18

from app.detectors.video_frames import InvalidVideoError, read_video_frames

WEIGHTS_PATH = (
    Path(__file__).resolve().parents[2]
    / "models"
    / "D3"
    / "resnet18-f37072fd.pth"
)

SAMPLE_FPS = 8
FRAME_SIZE = 224

CENTER_CROP = (
    "crop='if(gt(iw,ih),iw-2*floor(iw/10),iw)'"
    ":'if(gt(iw,ih),ih,ih-2*floor(ih/10))':exact=1"
)
VIDEO_FILTER = f"fps={SAMPLE_FPS},{CENTER_CROP},scale={FRAME_SIZE}:{FRAME_SIZE}:flags=bilinear"


def read_sampled_frames(video_path: Path) -> torch.Tensor:
    frames = read_video_frames(
        video_path,
        video_filter=VIDEO_FILTER,
        frame_size=FRAME_SIZE,
        max_frames=16,
        pixel_format="bgr24",
    )

    if len(frames) < 8:
        raise InvalidVideoError("视频可用帧不足，请上传至少约 2 秒的 MP4")

    frame_count = 16 if len(frames) >= 16 else 8
    return frames[:frame_count].float() / 255


@torch.inference_mode()
def detect_video(video_path: Path) -> tuple[float, int]:
    frames = read_sampled_frames(video_path)
    mean = frames.new_tensor([0.485, 0.456, 0.406]).view(1, 3, 1, 1)
    std = frames.new_tensor([0.229, 0.224, 0.225]).view(1, 3, 1, 1)

    encoder = resnet18(weights=None)
    weights = torch.load(WEIGHTS_PATH, map_location="cpu", weights_only=True)
    encoder.load_state_dict(weights)
    encoder.fc = torch.nn.Identity()
    encoder.eval()

    features = encoder((frames - mean) / std)
    distances = torch.linalg.vector_norm(torch.diff(features, dim=0), dim=1)
    score = torch.diff(distances).std().item()

    return score, frames.shape[0]
