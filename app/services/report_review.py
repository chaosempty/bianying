from hashlib import file_digest
from math import isfinite
from pathlib import Path
import re


# 下面是本项目的推理配置标识。修改权重、预处理或抽帧策略时同步升级。
PROFILES = {
    "CNNDetection": "cnn-blur_jpg_prob0.5-v1",
    "UniversalFakeDetect": "ufd-vit-l14-fc-center224-v1",
    "D3": "d3-resnet18-bgr224-8fps-v1",
    "AIGVDet": "aigv-resnet50-raft448-4fps-v1",
}

# 类型、分数字段、方向、参考分界
RULES = {
    "CNNDetection": ("image", "synthetic_score", "higher_more_synthetic", 0.5),
    "UniversalFakeDetect": ("image", "synthetic_score", "higher_more_synthetic", 0.5),
    "D3": ("video", "raw_score", "lower_more_synthetic", None),
    "AIGVDet": ("video", "raw_score", "higher_more_synthetic", 0.5),
}


def file_meta(path: Path, model: str) -> dict:
    with path.open("rb") as f:
        digest = file_digest(f, "sha256").hexdigest()
    return {"input_sha256": digest, "profile": PROFILES[model]}


def describe(report: dict) -> dict:
    data = report["result"]
    model = data.get("model")
    row = {
        "model": model, "profile": data.get("profile"),
        "signal": "unknown", "reason": "未登记该模型",
        "score": None, "direction": None, "reference": None,
    }
    if model not in RULES:
        return row

    media, field, direction, ref = RULES[model]
    score = data.get(field)
    row.update(direction=direction, reference=ref)
    if media == "video":
        row["sampling"] = {
            k: data.get(k) for k in (
                "sampled_frames", "first_sample_seconds", "last_sample_seconds",
                "rgb_score", "optical_flow_score",
            )
        }
    if (type(score) not in (float, int) or not isfinite(score)
            or score < 0 or (model != "D3" and score > 1)):
        return {**row, "reason": "分数缺失或超出模型范围"}
    row["score"] = score
    if report["media_type"] != media:
        return {**row, "reason": "媒体类型与检测器不匹配"}
    actual = data.get("score_direction", direction if media == "image" else None)
    if actual != direction:
        return {**row, "reason": "报告中的分数方向缺失或冲突"}
    if data.get("profile") != PROFILES[model]:
        return {**row, "reason": "旧报告或推理配置不匹配，请重新检测"}
    if ref is None:
        return {**row, "reason": "有分数方向，缺少适用的单条视频阈值"}
    if score == ref:
        return {**row, "reason": "恰好位于参考分界，暂不归类"}

    synthetic = score > ref if direction == "higher_more_synthetic" else score < ref
    row["signal"] = "synthetic_side" if synthetic else "real_side"
    row["reason"] = "仅按参考分界描述，尚未在目标数据上验证"
    return row


def review(reports: list[dict]) -> dict:
    if not 1 <= len(reports) <= 2:
        raise ValueError("请选择一到两份报告")
    rows = [describe(r) for r in reports]

    def finish(reason, relation="insufficient"):
        return {
            "relation": relation, "reason": reason, "rows": rows,
            "verdict": "uncertain",
            "notice": "缺少适用的本地验证依据，不能确定真伪或给出生成概率。",
        }

    if len(rows) == 1:
        return finish("单份报告只能解释该模型的输出。")
    left, right = reports
    if left["media_type"] != right["media_type"]:
        return finish("图片和视频不能配对。")
    a = left["result"].get("input_sha256")
    b = right["result"].get("input_sha256")
    if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) for x in (a, b)):
        return finish("缺少文件指纹，无法确认是同一份输入。")
    if a != b:
        return finish("文件内容不同，即使同名也不比较。")
    if rows[0]["model"] == rows[1]["model"]:
        return finish("同一个模型的重复检测不能算双模型对照。")
    if any(row["signal"] == "unknown" for row in rows):
        return finish("至少一路缺少可用的参考判断，请查看各行原因。")
    if rows[0]["signal"] != rows[1]["signal"]:
        return finish("两个模型的参考信号相反，请复核素材来源。", "disagree")
    side = "合成侧" if rows[0]["signal"] == "synthetic_side" else "真实侧"
    return finish(f"同一文件的两个模型都落在参考分界的{side}。", "agree")
