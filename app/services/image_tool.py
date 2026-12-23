from uuid import uuid4

from fastapi import HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, ValidationError

from app.services.image_detection import ImageModel, predict_image


class DetectArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    detector: ImageModel


IMAGE_TOOL = {
    "type": "function",
    "function": {
        "name": "detect_image",
        "description": "用指定的本地检测器检查本次上传的图片。每次选一个检测器。",
        "parameters": DetectArgs.model_json_schema(),
    },
}


class ImageTool:
    def __init__(self, file: UploadFile):
        self.file = file
        self.reports = {}
        self.results = {}

    def run(self, call) -> dict:
        if call.type != "function" or call.function.name != "detect_image":
            raise HTTPException(502, "模型请求了未知工具")
        try:
            args = DetectArgs.model_validate_json(call.function.arguments)
        except ValidationError:
            raise HTTPException(502, "模型返回的工具参数不合法") from None

        key = args.detector
        if key not in self.results:
            prediction = predict_image(self.file, key)
            report_id = "image-" + uuid4().hex
            self.reports[report_id] = prediction.model_dump()
            self.results[key] = {
                "model": prediction.model,
                "synthetic_score": prediction.synthetic_score,
                "score_direction": "higher_more_synthetic",
            }
        return self.results[key]
