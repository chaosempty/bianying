from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Literal

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from app.detectors.cnn_detection import detect_image as detect_with_cnn
from app.detectors.universal_fake_detect import detect_image as detect_with_universal
from app.services.report_review import file_meta

ImageModel = Literal["cnn_detection", "universal_fake_detect"]
IMAGE_DETECTORS = {
    "cnn_detection": ("CNNDetection", detect_with_cnn),
    "universal_fake_detect": ("UniversalFakeDetect", detect_with_universal),
}
inference_lock = Lock()


class ImagePrediction(BaseModel):
    filename: str
    model: str
    synthetic_score: float = Field(ge=0, le=1)
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile: str



def predict_image(file: UploadFile, model: ImageModel) -> ImagePrediction:
    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png"}:
        raise HTTPException(415, "只支持 JPG 和 PNG 图片")
    if file.size is not None and file.size > 10 * 1024 * 1024:
        raise HTTPException(413, "图片不能超过 10 MiB")

    with TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / f"upload{suffix}"
        # 第二个检测器读取同一张图片时，文件指针可能已经到末尾。
        file.file.seek(0)
        with path.open("wb") as output:
            copyfileobj(file.file, output)

        try:
            with Image.open(path) as image:
                if image.format not in {"JPEG", "PNG"}:
                    raise HTTPException(415, "图片格式不支持")
                if image.width * image.height > 20_000_000:
                    raise HTTPException(413, "图片分辨率过高")
                image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
            raise HTTPException(415, "图片损坏或无法读取") from None

        name, detector = IMAGE_DETECTORS[model]
        meta = file_meta(path, name)
        with inference_lock:
            score = detector(path)

    return ImagePrediction(
        filename=filename, model=name, synthetic_score=score, **meta,
    )
