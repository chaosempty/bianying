import subprocess
from pathlib import Path

import torch
from imageio_ffmpeg import get_ffmpeg_exe


class InvalidVideoError(ValueError):
    pass


def read_video_frames(
    video_path: Path,
    *,
    video_filter: str,
    frame_size: int,
    max_frames: int,
    pixel_format: str = "rgb24",
) -> torch.Tensor:
    command = [
        get_ffmpeg_exe(),
        "-nostdin",
        "-loglevel", "error",
        "-filter_threads", "2",
        "-f", "mp4",
        "-i", str(video_path),
        "-map", "0:V:0",
        "-vf", video_filter,
        "-frames:v", str(max_frames),
        "-pix_fmt", pixel_format,
        "-threads", "1",
        "-f", "rawvideo",
        "pipe:1",
    ]

    try:
        result = subprocess.run(
            command, capture_output=True, check=True, timeout=30,
        )
    except subprocess.CalledProcessError as exc:
        raise InvalidVideoError("无法解码此 MP4 视频") from exc
    except subprocess.TimeoutExpired as exc:
        raise InvalidVideoError("视频抽帧超时") from exc

    if not result.stdout:
        raise InvalidVideoError("视频里没有可用帧")

    pixels = torch.frombuffer(bytearray(result.stdout), dtype=torch.uint8)
    return pixels.reshape(-1, frame_size, frame_size, 3).permute(0, 3, 1, 2)