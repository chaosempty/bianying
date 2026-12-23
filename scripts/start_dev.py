"""Start the local API, video worker and Vue app in a single Windows console."""

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
API_URL = "http://127.0.0.1:8000"
WEB_URL = "http://127.0.0.1:3000"
http = build_opener(ProxyHandler({}))


def check_port(port):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(
                f"端口 {port} 无法使用。若已经启动过辨影，请先关闭原来的服务窗口。{exc}"
            ) from exc


def check_services(services):
    for name, process in services.items():
        if process.poll() is not None:
            raise RuntimeError(f"{name} 已退出，请检查上方日志。")


def show_worker_output(worker, ready):
    for line in worker.stdout:
        print(line, end="")
        if "视频 Worker 已启动" in line:
            ready.set()


def wait_for_url(url, services):
    deadline = monotonic() + 90
    while monotonic() < deadline:
        check_services(services)
        try:
            with http.open(url, timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            pass
        sleep(0.3)
    raise RuntimeError(f"等待服务启动超时，请检查 {url} 和上方日志。")


def wait_for_enter(stop):
    if sys.stdin.readline():
        stop.set()


def main():
    node = shutil.which("node.exe")
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    if not node:
        raise RuntimeError("找不到 Node.js，请检查 node.exe 是否在 PATH 中。")
    if not vite.is_file():
        raise RuntimeError("缺少 Vite，请在 frontend 目录执行 npm.cmd install。")
    check_port(8000)
    check_port(3000)

    services = {}
    worker_ready = Event()
    try:
        print("正在启动辨影 API 和视频 Worker，首次加载模型可能需要一点时间。")
        services["FastAPI"] = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", "8000", "--no-access-log"],
            cwd=ROOT, stdin=subprocess.DEVNULL,
        )
        worker = subprocess.Popen(
            [sys.executable, "-u", "-m", "app.services.video_worker"],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, encoding="utf-8",
        )
        services["视频 Worker"] = worker
        Thread(target=show_worker_output, args=(worker, worker_ready), daemon=True).start()
        wait_for_url(API_URL + "/health", services)
        deadline = monotonic() + 90
        while not worker_ready.wait(0.3):
            check_services(services)
            if monotonic() > deadline:
                raise RuntimeError("视频 Worker 启动超时，请检查上方日志。")

        print("正在启动前端…")
        services["Vite"] = subprocess.Popen(
            [node, str(vite), "--port", "3000", "--strictPort", "--clearScreen", "false"],
            cwd=FRONTEND, stdin=subprocess.DEVNULL,
        )
        wait_for_url(WEB_URL, services)
        print(f"辨影已就绪  {WEB_URL}\n接口文档    {API_URL}/docs")
        if "--no-browser" not in sys.argv:
            webbrowser.open(WEB_URL)
        print("请保持此窗口开启。按回车停止全部服务。")
        stop = Event()
        Thread(target=wait_for_enter, args=(stop,), daemon=True).start()
        while not stop.wait(0.5):
            check_services(services)
    finally:
        print("正在停止本次启动的服务…")
        for process in reversed(services.values()):
            if process.poll() is None:
                process.terminate()
            process.wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (RuntimeError, OSError) as exc:
        print(f"启动或运行失败：{exc}", file=sys.stderr)
        sys.exit(1)
