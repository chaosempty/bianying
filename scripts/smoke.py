"""Windows 启动验收。隔离业务库和上传文件，保留已有 Docker 服务。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from time import monotonic, sleep
from uuid import uuid4

import httpx
import psutil


def wait_ready(proc, http):
    deadline = monotonic() + 310
    # 先等本次启动器确认端口检查成功，避免误连其他已运行的同名服务。
    while monotonic() < deadline and proc.poll() is None:
        if len(psutil.Process(proc.pid).children()) < 3:
            sleep(.4)
            continue
        try:
            if (http.get("/health", timeout=2).json() == {"status": "ok"}
                    and "/src/main.ts" in http.get("http://127.0.0.1:3000/", timeout=2).text):
                return
        except (httpx.HTTPError, ValueError):
            pass
        sleep(.5)
    raise RuntimeError("启动器未就绪，请检查端口、Docker 与模型依赖")


@contextmanager
def application(mode):
    with tempfile.TemporaryDirectory(prefix="bianying-smoke-") as root:
        env = {**os.environ, "BIANYING_RUNTIME_DIR": root, "PYTHONUTF8": "1"}
        proc = subprocess.Popen([sys.executable, "-u", "-m", "scripts.start_dev",
                                 "--mode", mode, "--no-browser"],
                                stdin=subprocess.PIPE, env=env)
        try:
            with httpx.Client(base_url="http://127.0.0.1:8000", timeout=360, trust_env=False) as http:
                wait_ready(proc, http)
                yield http
        finally:
            if proc.poll() is None:
                proc.communicate(input=b"\n", timeout=330)
            if proc.returncode:
                raise RuntimeError("启动器异常退出")


def post_chat(http, base, question, sample=None):
    files = None
    if sample:
        files = {"file": (sample, (Path("samples") / sample).read_bytes())}
    start = monotonic()
    first = None
    with http.stream("POST", base + "/chat/assistant", data={"content": question}, files=files,
                     headers={"Idempotency-Key": uuid4().hex}) as response:
        response.raise_for_status()
        done = None
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            first = first or monotonic()
            packet = json.loads(line[6:])
            if packet["type"] == "error":
                raise RuntimeError("对话失败，检查请求 " + response.headers["x-request-id"])
            if packet["type"] == "done":
                done = packet
    if not done or not first:
        raise RuntimeError("未收到提交回执")
    print(json.dumps({"case": sample or "text", "request_id": response.headers["x-request-id"],
                      "first_event_ms": round(1000*(first-start)),
                      "receipt_ms": round(1000*(monotonic()-start)),
                      "calls": done.get("agent", {}).get("tool_count", 0)}), flush=True)
    return done


def exercise(http):
    account = {"username": "smoke_" + secrets.token_hex(5), "password": secrets.token_urlsafe(20)}
    for route in ("register", "login"):
        http.post("/auth/" + route, json=account).raise_for_status()
    path = "/conversations/" + http.post("/conversations", json={"title": "验收"}).raise_for_status().json()["conversation_id"]
    # 比较相同读操作，所有请求仅针对临时账号。
    for workers in (1, 4):
        start = monotonic()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for response in pool.map(http.get, [path] * 16):
                response.raise_for_status()
        print(json.dumps({"readers": workers, "requests": 16, "ms": round((monotonic()-start)*1000)}))
    return path


def live(http, base):
    first = post_chat(http, base, "解释一下合成分数")
    assert first["agent"]["tool_count"] == 0
    rule = post_chat(http, base, "D3 是不是越高越假？")
    assert rule["agent"]["tool_count"] >= 1
    image = post_chat(http, base, "两个模型都测一下", "fake.png")
    assert len(image["detections"]) == 2
    post_chat(http, base, "为什么刚才两份报告的结果不一样？")
    assert len(http.get(base).json()["reports"]) == 2
    start = monotonic()
    video = post_chat(http, base, "跑两种模型，再查 JPEG Q60 下的论文数据", "flower.mp4")
    while monotonic() - start < 360:
        rows = http.get(base + "/videos/insights").raise_for_status().json()
        ready = next((r for r in rows if r["message_id"] == video["message_id"]), None)
        if ready and ready["state"] not in ("waiting", "running"):
            assert ready["state"] == "done" and "缺少同条件" in ready["answer"]
            assert len(http.get(base).json()["reports"]) == 4
            print(json.dumps({"video_total_ms": round(1000*(monotonic()-start)),
                              "sources": len(ready["sources"])}))
            return
        sleep(1)
    raise TimeoutError("未等到视频解读")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["lite", "full"], default="lite")
    parser.add_argument("--live", action="store_true", help="使用真实样例和付费云端模型")
    args = parser.parse_args()
    if args.live and args.mode != "full":
        parser.error("--live 要求 --mode full")
    stop = threading.Event()
    peak = 0
    def sample():
        nonlocal peak
        current = psutil.Process()
        while not stop.wait(.2):
            amount = 0
            for p in [current, *current.children(recursive=True)]:
                try:
                    amount += p.memory_info().rss
                except psutil.Error:
                    pass
            peak = max(peak, amount)
    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        with application(args.mode) as http:
            base = exercise(http)
            if args.live:
                live(http, base)
    finally:
        stop.set()
        thread.join()
        print(json.dumps({"mode": args.mode, "peak_tree_mib": round(peak/1024**2, 1)}))


if __name__ == "__main__":
    main()
