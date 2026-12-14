"""更新执行者的状态机：拉取、比对、重建、健康检查、回滚。

真正跑 docker 的部分用替身顶掉——这里要验的是「哪一步失败会变成什么状态」，
而不是 docker 本身对不对。
"""

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ops_updater", REPO_ROOT / "ops" / "updater" / "updater.py")
updater = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(updater)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    folder = tmp_path / "update"
    folder.mkdir()
    for name, value in (
        ("UPDATE_DIR", folder),
        ("REQUEST", folder / "request.json"),
        ("RUNNING", folder / "running.json"),
        ("STATUS", folder / "status.json"),
        ("ALIVE", folder / "updater.alive"),
        ("IMAGE_REF", "ghcr.io/owner/app:latest"),
        ("HEALTH_TIMEOUT", 2),
    ):
        monkeypatch.setattr(updater, name, value)
    monkeypatch.delenv("APP_REGISTRY_USER", raising=False)
    monkeypatch.delenv("APP_REGISTRY_TOKEN", raising=False)
    return folder


class FakeDocker:
    """只回答 updater 真会问的那几个问题。"""

    def __init__(self, *, pull=(0, "pulled"), up=(0, "started"),
                 ids=("sha256:old", "sha256:new"), health="healthy"):
        self.calls: list[list[str]] = []
        self.pull, self.up, self.health = pull, up, health
        self.ids = list(ids)
        self.pulls = 0

    def __call__(self, *args, timeout=600, env=None):
        self.calls.append(list(args))
        joined = " ".join(args)
        if args[:2] == ("docker", "image") and "{{.Id}}" in joined:
            return 0, self.ids[min(self.pulls, 1)]
        if args[:2] == ("docker", "image"):
            return 0, "a" * 40  # org.opencontainers.image.revision
        if args[:2] == ("docker", "inspect"):
            return 0, self.health
        if "pull" in args:
            self.pulls += 1
            return self.pull
        if "up" in args:
            return self.up
        return 0, ""

    def commands(self) -> list[str]:
        return [" ".join(call) for call in self.calls]


def _status(folder: Path) -> dict:
    return json.loads((folder / "status.json").read_text(encoding="utf-8"))


def test_pull_failure_stops_before_touching_containers(sandbox, monkeypatch):
    docker = FakeDocker(pull=(1, "manifest unknown"))
    monkeypatch.setattr(updater, "run", docker)

    updater.perform({"id": "r1"})

    status = _status(sandbox)
    assert status["phase"] == "failed"
    assert "拉取失败" in status["message"]
    assert not any(" up " in f" {cmd} " for cmd in docker.commands())


def test_same_image_does_not_recreate(sandbox, monkeypatch):
    """仓库没变化就不要重建，白白断一次页面。"""
    docker = FakeDocker(ids=("sha256:old", "sha256:old"))
    monkeypatch.setattr(updater, "run", docker)

    updater.perform({"id": "r2"})

    assert _status(sandbox)["phase"] == "current"
    assert not any("up -d" in cmd for cmd in docker.commands())


def test_successful_update_reports_new_commit(sandbox, monkeypatch):
    docker = FakeDocker()
    monkeypatch.setattr(updater, "run", docker)

    updater.perform({"id": "r3"})

    status = _status(sandbox)
    assert status["phase"] == "done"
    assert status["to_commit"] == "a" * 40
    assert any("compose" in cmd and "pull" in cmd and "web" in cmd and "expert" in cmd
               for cmd in docker.commands())


def test_unhealthy_container_rolls_back(sandbox, monkeypatch):
    """新镜像起不来就把标签指回旧镜像重建，别把坏版本留在线上。"""
    docker = FakeDocker(health="unhealthy")
    monkeypatch.setattr(updater, "run", docker)

    updater.perform({"id": "r4"})

    status = _status(sandbox)
    assert status["phase"] == "failed"
    assert status["rolled_back"] is True
    assert any("tag" in cmd for cmd in docker.commands())


def test_take_request_hands_over_atomically(sandbox):
    """重命名既当锁又当交接：一次请求只会被取走一次。"""
    (sandbox / "request.json").write_text(json.dumps({"id": "r5", "by": "web-console"}), encoding="utf-8")

    assert updater.take_request() == {"id": "r5", "by": "web-console"}
    assert (sandbox / "running.json").exists()
    assert not (sandbox / "request.json").exists()
    assert updater.take_request() is None


def test_malformed_request_is_reported_not_crashed(sandbox):
    (sandbox / "request.json").write_text("{ not json", encoding="utf-8")
    assert updater.take_request() == {"id": "", "malformed": True}


def _load_release():
    spec = importlib.util.spec_from_file_location("web_release_for_updater", REPO_ROOT / "web" / "release.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_handoff_across_the_shared_directory(sandbox, monkeypatch):
    """两边的契约就是这个目录：web 写、updater 取。字段对不上就白搭。"""
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(sandbox))
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_MODE", "sidecar")
    monkeypatch.setenv("APP_MODE", "image")
    sent = _load_release().dispatch("web-console")

    assert sent["status"] == "dispatched"
    taken = updater.take_request()
    assert taken["id"] == sent["id"]
    assert taken["by"] == "web-console"


def test_compose_passes_override_file_too(sandbox, tmp_path, monkeypatch):
    """宿主机那份 compose 会自动带 override，少带一个就是静默建错容器。"""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setattr(updater, "COMPOSE_DIR", proj)
    monkeypatch.setattr(updater, "COMPOSE_FILE", proj / "docker-compose.yml")
    assert updater.compose_files() == [proj / "docker-compose.yml"]

    (proj / "docker-compose.override.yml").write_text("services: {}\n", encoding="utf-8")
    assert [p.name for p in updater.compose_files()] == [
        "docker-compose.yml", "docker-compose.override.yml",
    ]

    seen = []
    monkeypatch.setattr(updater, "run", lambda *a, **k: (seen.append(a), (0, ""))[1])
    updater.compose("up", "-d")
    assert seen[0][:2] == ("docker", "compose")
    assert seen[0].count("-f") == 2


def test_entrypoint_hands_volumes_back_to_app():
    """卷里的文件可能不属于 app，容器得起于 root 先 chown 再降权，否则改排班写不进去。

    updater 要碰 docker.sock，必须在 compose 里覆盖 entrypoint 保住 root。
    """
    import yaml

    entry = (REPO_ROOT / "ops" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "chown -R" in entry and "setpriv" in entry
    assert "/app/08-staffing" in entry and "/data" in entry

    compose = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert services["updater"].get("entrypoint"), "updater 不能被镜像 entrypoint 降权"
    assert services["updater"].get("user") == "0:0"
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ENTRYPOINT" in dockerfile and "\nUSER app\n" not in dockerfile

