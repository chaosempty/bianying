"""在项目根目录运行 python -m app.measure。每个样本只跑一次。"""
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch

import psutil

from app.detectors.cnn_detection import detect_image
from app.services.video_detection import run_video_detection
from app.agents import research


ROOT = Path(__file__).resolve().parents[1]
PROC = psutil.Process()
MIB = 1024 ** 2


def tree_mib():
    total = 0
    for proc in [PROC, *PROC.children(recursive=True)]:
        try:
            total += proc.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return round(total / MIB, 1)


def measure(name, action):
    readings = [tree_mib()]
    stop = Event()

    # 只统计当前进程树的 RSS，覆盖 CNNDetection 单独启动的 Python 子进程。
    def sample():
        while not stop.wait(0.1):
            readings.append(tree_mib())

    sampler = Thread(target=sample, daemon=True)
    sampler.start()
    psutil.cpu_percent(interval=None)
    start = perf_counter()
    try:
        result = action()
    finally:
        ms = (perf_counter() - start) * 1000
        # 整机 CPU 是这段时间的平均值，极短测量不报告。
        cpu = psutil.cpu_percent(interval=None) if ms >= 100 else None
        stop.set()
        sampler.join()
    readings.append(tree_mib())
    print(json.dumps({
        "case": name, "elapsed_ms": round(ms, 1),
        "start_mib": readings[0], "sampled_peak_mib": max(readings),
        "samples": len(readings), "system_cpu_pct": cpu,
    }), flush=True)
    return result


def offline_graph(report):
    async def fake_retrieve(condition):
        return {
            "compare_d3": {"status": "unavailable"},
            "search_d3": {"status": "ok", "hits": [
                {"chunk_id": "demo", "text": "测试摘要", "page": 1}
            ]},
        }

    reply = {"answer": "模拟回复", "model": "mock", "total_tokens": 0}
    with patch.object(research, "retrieve", fake_retrieve), patch.object(
        research, "generate", return_value=reply
    ):
        result = research.run_research("qwen", [report], "benchmark", "解释视频分数")
    assert result["tool_status"]["compare_d3"] == "unavailable"
    return result


if __name__ == "__main__":
    print(json.dumps({
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "available_mib_before": round(psutil.virtual_memory().available / MIB, 1),
        "process_mib_before": tree_mib(),
    }), flush=True)
    measure("cnn_cpu", lambda: detect_image(ROOT / "samples/fake.png"))
    video = measure("d3_cpu", lambda: run_video_detection(
        ROOT / "samples/flower.mp4", "flower.mp4", "d3"
    ))
    report = video.model_dump(include={"model", "encoder", "raw_score", "score_direction"})
    measure("graph_mock_io", lambda: offline_graph(report))
