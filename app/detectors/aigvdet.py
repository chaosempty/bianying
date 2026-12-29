from argparse import Namespace
from pathlib import Path

import torch
from torchvision.transforms.functional import normalize

from app.detectors.video_frames import InvalidVideoError, read_video_frames

MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "AIGVDet"
SAMPLE_FPS = 4
FRAME_SIZE = 448
VIDEO_FILTER = (
    f"fps={SAMPLE_FPS},"
    "pad='max(iw,448)':'max(ih,448)':(ow-iw)/2:(oh-ih)/2,"
    "crop=448:448:exact=1"
)


def score_branch(frames: torch.Tensor, checkpoint: str) -> float:
    from models.AIGVDet.networks.resnet import resnet50
    model = resnet50(num_classes=1)
    weights = torch.load(
        MODEL_DIR / "checkpoints" / checkpoint,
        map_location="cpu",
        weights_only=True,
    )
    model.load_state_dict(weights["model"])
    model.eval()

    inputs = normalize(
        frames.float() / 255,
        mean=[0.485, 0.456, 0.406],
        std=[0.229, 0.224, 0.225],
    )
    scores = [model(batch).sigmoid() for batch in inputs.split(2)]
    return torch.cat(scores).mean().item()


@torch.inference_mode()
def detect_video(video_path: Path) -> tuple[float, float, int]:
    from models.AIGVDet.core.raft import RAFT
    from models.AIGVDet.core.utils.flow_viz import flow_to_image

    frames = read_video_frames(
        video_path,
        video_filter=VIDEO_FILTER,
        frame_size=FRAME_SIZE,
        max_frames=8,
    )
    if len(frames) < 2:
        raise InvalidVideoError("视频可用帧不足，无法计算光流")

    rgb_score = score_branch(frames, "original.pth")

    raft = RAFT(Namespace(small=False, mixed_precision=False))
    weights = torch.load(
        MODEL_DIR / "raft_model" / "raft-things.pth",
        map_location="cpu",
        weights_only=True,
    )
    raft.load_state_dict({
        key.removeprefix("module."): value for key, value in weights.items()
    })
    raft.eval()

    flow_images = []
    frames = frames.float()
    for left, right in zip(frames[:-1], frames[1:]):
        _, flow = raft(left[None], right[None], iters=20, test_mode=True)
        flow_array = flow[0].permute(1, 2, 0).numpy()
        # 匹配官方 demo 经 OpenCV 保存后再用 Pillow 读取时的通道顺序。
        image = flow_to_image(flow_array, convert_to_bgr=True)
        flow_images.append(torch.from_numpy(image).permute(2, 0, 1))

    optical_flow_score = score_branch(torch.stack(flow_images), "optical.pth")
    return rgb_score, optical_flow_score, len(frames)
