"""构造的规则测试样例。运行 python -m app.review_demo，不写入数据库。"""

from app.services.report_review import PROFILES, review


def sample(model, score, digest="a" * 64):
    return {
        "media_type": "image",
        "result": {
            "filename": "same.png",
            "model": model, "synthetic_score": score,
            "profile": PROFILES[model], "input_sha256": digest,
        },
    }


def main():
    left = sample("CNNDetection", 0.92)
    right = sample("UniversalFakeDetect", 0.81)
    old = sample("UniversalFakeDetect", 0.81)
    old["result"].pop("input_sha256")
    cases = [
        ("同侧", [left, right], "agree"),
        ("相反", [left, sample("UniversalFakeDetect", 0.12)], "disagree"),
        ("同名不同内容", [left, sample("UniversalFakeDetect", 0.81, "b" * 64)], "insufficient"),
        ("旧报告", [left, old], "insufficient"),
        ("重复模型", [left, left], "insufficient"),
        ("临界点", [left, sample("UniversalFakeDetect", 0.5)], "insufficient"),
        ("无效值", [left, sample("UniversalFakeDetect", float("nan"))], "insufficient"),
        ("单份", [left], "insufficient"),
    ]
    for name, reports, expected in cases:
        result = review(reports)
        assert result["relation"] == expected, name
        assert result["verdict"] == "uncertain", name
        print(name, result["relation"], result["reason"])


if __name__ == "__main__":
    main()
