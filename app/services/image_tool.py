from subprocess import CalledProcessError, TimeoutExpired
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, ValidationError

from app.services.image_detection import ImageModel, predict_image
from app.core.context import AgentContext
from app.services.attachment_service import open_image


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
    def __init__(self, file: UploadFile | AgentContext):
        self.source = file

        self.reports = {}
        self.results = {}

    def run(self, call) -> dict:
        if call.type != "function" or call.function.name != "detect_image":
            raise HTTPException(502, "模型请求了未知工具")
        try:
            args = DetectArgs.model_validate_json(call.function.arguments)
        except ValidationError:
            raise HTTPException(502, "模型返回的工具参数不合法") from None

        return self.detect(args.detector)

    def detect(self, key: ImageModel) -> dict:
        if key not in self.results:
            try:
                if isinstance(self.source, AgentContext):
                    with open_image(self.source) as upload:
                        prediction = predict_image(upload, key)
                else:
                    prediction = predict_image(self.source, key)

            except TimeoutExpired:
                raise HTTPException(504, "本机图片检测超时，请稍后重试或换用较小的图片") from None
            except (CalledProcessError, FileNotFoundError):
                raise HTTPException(503, "本机图片检测无法运行，请检查检测器依赖和模型权重") from None
            report_id = "image-" + uuid4().hex
            self.reports[report_id] = prediction.model_dump()
            self.results[key] = {
                "model": prediction.model,
                "synthetic_score": prediction.synthetic_score,
                "score_direction": "higher_more_synthetic",
            }
        return self.results[key]
