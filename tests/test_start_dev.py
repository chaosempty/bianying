"""启动器测试不连接 Docker，也不终止真实进程。"""
from unittest.mock import Mock

import pytest

from scripts import start_dev as dev


@pytest.fixture
def stack(monkeypatch):
    monkeypatch.setattr(dev, "ensure_engine", Mock())
    monkeypatch.setattr(dev, "docker", Mock(return_value=""))
    monkeypatch.setattr(dev.subprocess, "run", Mock(return_value=Mock(returncode=0)))
    compose = Mock()
    monkeypatch.setattr(dev, "compose", compose)
    return compose


def test_lite_skips_docker(monkeypatch):
    monkeypatch.setattr(dev.shutil, "which", lambda _: "node.exe")
    monkeypatch.setattr(dev.Path, "is_file", lambda _: True)
    monkeypatch.setattr(dev, "check_port", Mock())
    monkeypatch.setattr(dev, "databases", Mock(side_effect=AssertionError("Docker 被调用")))
    app = Mock()
    monkeypatch.setattr(dev, "run_application", app)
    dev.main(["--mode", "lite", "--no-browser"])
    app.assert_called_once()
    assert app.call_args.args[-1] is True


def test_docker_desktop_starts_only_if_engine_offline(monkeypatch):
    monkeypatch.setattr(dev.shutil, "which", lambda _: "docker.exe")
    docker = Mock(side_effect=[RuntimeError("offline"), "", "ready", "ready"])
    monkeypatch.setattr(dev, "docker", docker)
    dev.ensure_engine()
    dev.ensure_engine()
    assert [call.args[0] for call in docker.call_args_list] == ["info", "desktop", "info", "info"]


def test_legacy_containers_block_startup(stack):
    dev.docker.return_value = "bianying-milvus\nother-app"
    with pytest.raises(RuntimeError, match="旧容器"), dev.databases():
        pytest.fail("旧容器未停止")
    stack.assert_not_called()


@pytest.mark.parametrize("existing", [set(), {"redis", "neo4j"}, dev.STACK])
def test_stop_only_our_containers(stack, monkeypatch, existing):
    monkeypatch.setattr(dev, "active_services", Mock(side_effect=[existing, dev.STACK]))
    with dev.databases():
        assert not any(c.args[0] == "stop" for c in stack.call_args_list)
        assert any(c.args[0] == "up" and "--no-recreate" in c.args for c in stack.call_args_list)
        assert any(c.args[0] == "exec" and "etcd" in c.args for c in stack.call_args_list)
        assert dev.subprocess.run.call_args.args[0][-1] == "scripts.check_databases"
    stops = [set(c.args[1:]) for c in stack.call_args_list if c.args[0] == "stop"]
    assert stops == ([dev.STACK - existing] if existing != dev.STACK else [])


def test_partial_startup_rolls_back_new_services(stack, monkeypatch):
    monkeypatch.setattr(dev, "active_services", Mock(side_effect=[{"redis"}, {"redis", "etcd"}]))
    stack.side_effect = ["", RuntimeError("up failed"), ""]
    with pytest.raises(RuntimeError, match="up failed"), dev.databases():
        pytest.fail("不应进入应用启动阶段")
    assert stack.call_args.args == ("stop", "etcd")


def test_database_failure_stops_startup(stack, monkeypatch):
    monkeypatch.setattr(dev, "active_services", Mock(side_effect=[set(), dev.STACK]))
    dev.subprocess.run.return_value.returncode = 1
    with pytest.raises(RuntimeError, match="数据库未就绪"), dev.databases():
        pytest.fail("数据库未就绪")
    assert set(stack.call_args.args[1:]) == dev.STACK
