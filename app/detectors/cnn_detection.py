
from pathlib import Path
import re
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR= PROJECT_ROOT / "models" / "cnn-detection-reference"

def detect_image(image_path: Path) -> float:
    result = subprocess.run(
        [
            sys.executable,
            str(MODEL_DIR / "demo.py"),
            "--use_cpu",
            "-f", str(image_path),
            "-m", str(MODEL_DIR / "weights" / "blur_jpg_prob0.5.pth"),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )

    match = re.search(
        r"probability of being synthetic:\s*(\d+(?:\.\d+)?)%",
        result.stdout,
    )
    if match is None:
        raise ValueError("检测脚本未返回分数")

    return float(match.group(1)) / 100
