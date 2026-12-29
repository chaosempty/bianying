"""Launch Bianying in full or lightweight mode from one Windows console."""

import argparse
from contextlib import contextmanager, nullcontext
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
STACK = {"redis", "etcd", "milvus", "neo4j"}
LEGACY = {"bianying-redis", "bianying-milvus", "bianying-neo4j"}


def docker(*args, timeout=20):
    # 只操作本机 Docker Desktop，避免误用用户当前选择的远程 context。
    command = ["docker"]
    if args[0] != "desktop":
        command.extend(["--context", "desktop-linux"])
    try:
        result = subprocess.run(
            [*command, *args], cwd=ROOT, stdin=subprocess.DEVNULL, timeout=timeout,
            capture_output=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as exc:
        raise RuntimeError("找不到 docker 命令，请检查 Docker Desktop 和 PATH。") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Docker {args[0]} 操作超过 {timeout} 秒。") from exc
    if result.returncode:
        reason = result.stderr.strip().splitlines()
        raise RuntimeError(reason[-1] if reason else f"Docker {args[0]} 执行失败。")
    return result.stdout.strip()


def ensure_engine():
    if not shutil.which("docker"):
        raise RuntimeError("未找到 Docker Desktop，请先安装或使用轻量模式。")
    try:
        docker("info", "--format", "{{.ServerVersion}}", timeout=8)
        return
    except RuntimeError:
        print("本机 Docker 引擎暂不可用，正在启动 Docker Desktop…")
    try:
        docker("desktop", "start", "--timeout", "120", timeout=130)
        docker("info", "--format", "{{.ServerVersion}}")
    except RuntimeError as exc:
        raise RuntimeError(f"请检查 Docker Desktop 是否处于 Linux 容器模式。{exc}") from exc


def compose(*args, timeout=20):
    return docker("compose", "-f", "compose.yaml", "-p", "bianying-core",
                  *args, timeout=timeout)


def active_services():
    return STACK.intersection(compose("ps", "--services", "--status", "running").splitlines())


@contextmanager
def databases():
    print("正在检查 Docker Desktop 和辨影数据库…")
    ensure_engine()
    old = LEGACY.intersection(docker("ps", "--format", "{{.Names}}").splitlines())
    if old:
        raise RuntimeError("旧容器仍在运行，请先停止 " + "、".join(sorted(old)) +
                           "，避免重复占用端口或数据卷。")
    compose("config", "--quiet")
    existing = active_services()
    if existing:
        print("复用已运行的服务：" + "、".join(sorted(existing)))
    started = None
    try:
        print("正在启动 Compose，等待 Redis 和 etcd 健康检查…")
        compose("up", "-d", "--no-recreate", "--wait", "--wait-timeout", "120",
                timeout=240)
        running = active_services()
        started = running - existing
        if STACK - running:
            raise RuntimeError("未运行的服务：" + "、".join(sorted(STACK - running)))
        compose("exec", "-T", "etcd", "/usr/local/bin/etcdctl", "endpoint", "health")
        print("etcd 健康检查通过，正在验证三个数据库的连接…")
        # 单独进程验证，完成后释放向量库客户端占用的内存。
        try:
            result = subprocess.run(
                [sys.executable, "-u", "-m", "scripts.check_databases"],
                cwd=ROOT, stdin=subprocess.DEVNULL, timeout=120,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("数据库连接检查超时。") from exc
        if result.returncode:
            raise RuntimeError("数据库未就绪，请检查上方的服务名和错误提示。")
        yield
    finally:
        try:
            # up 中途出错也有可能已启动部分容器。
            if started is None:
                started = active_services() - existing
            if started:
                print("正在停止本次启动的容器：" + "、".join(sorted(started)))
                compose("stop", *sorted(started), timeout=240)
        except (OSError, RuntimeError) as exc:
            print(f"未能完成容器清理，请用 docker compose ps 检查。{exc}", file=sys.stderr)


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


def main(argv=None):
    parser = argparse.ArgumentParser(description="辨影本地启动器")
    parser.add_argument("--mode", choices=("full", "lite"), default="full",
                        help="full 启动数据库和应用，lite 只启动应用")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    full = args.mode == "full"
    if full:
        print("辨影 · 完整模式（Docker + API + 视频 Worker + 网页）")
    else:
        print("辨影 · 轻量模式（不启动或停止 Docker 服务）")
        print("聊天中的图片、视频检测和报告查询需要已运行的 Redis。")
    node = shutil.which("node.exe")
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    if not node:
        raise RuntimeError("找不到 Node.js，请检查 node.exe 是否在 PATH 中。")
    if not vite.is_file():
        raise RuntimeError("缺少 Vite，请在 frontend 目录执行 npm.cmd install。")
    check_port(8000)
    check_port(3000)

    with databases() if full else nullcontext():
        run_application(node, vite, args.no_browser)


def run_application(node, vite, no_browser):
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
        if not no_browser:
            webbrowser.open(WEB_URL)
        print("请保持窗口开启，等视频任务完成后按回车停止本次启动的服务。")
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
        print("如遇数据库问题，可用 docker compose ps -a 排查，或双击 启动辨影-轻量.bat。")
        sys.exit(1)
