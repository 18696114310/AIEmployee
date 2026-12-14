"""版本信息：镜像模式的仓库查询、标签比对，以及源码模式的 git 兜底。

仓库请求全部走 httpx 的 MockTransport，测试不碰网络。
"""

import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_release", REPO_ROOT / "web" / "release.py")
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

IMAGE = "ghcr.io/owner/app:latest"
COMMIT = "b" * 40


def _manifest_list(digest: str = "sha256:" + "a" * 64) -> dict:
    return {
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {"digest": "sha256:" + "1" * 64, "platform": {"os": "linux", "architecture": "arm64"}},
            {"digest": "sha256:" + "2" * 64, "platform": {"os": "linux", "architecture": "amd64"}},
        ],
    }


def _handler(revision: str = COMMIT, *, status: int = 200, manifest_digest: str = "sha256:" + "9" * 64):
    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/token" in url:
            return httpx.Response(200, json={"token": "t"})
        if "/manifests/" in url:
            if status != 200:
                return httpx.Response(status)
            # 按 digest 问的那一次才回单架构清单；按 tag 问的回索引。
            # 不能用具体 digest 值判断，否则测试只在某一种架构上成立。
            if "/manifests/sha256:" in url:
                body = {
                    "mediaType": "application/vnd.oci.image.manifest.v1+json",
                    "config": {"digest": "sha256:" + "3" * 64},
                }
            else:
                body = _manifest_list()
            return httpx.Response(200, json=body, headers={"Docker-Content-Digest": manifest_digest})
        if "/blobs/" in url:
            return httpx.Response(
                200,
                json={
                    "config": {
                        "Labels": {
                            "org.opencontainers.image.revision": revision,
                            "org.opencontainers.image.version": "2.3.0",
                            "org.opencontainers.image.created": "2026-12-12T03:00:00Z",
                        }
                    }
                },
            )
        return httpx.Response(404)

    return handle


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), timeout=2.0)


def test_parse_image_variants():
    assert release.parse_image("ghcr.io/owner/app:2.1") == {
        "host": "ghcr.io", "repository": "owner/app", "tag": "2.1", "digest": "",
    }
    nginx = release.parse_image("nginx:1.25")
    assert (nginx["host"], nginx["repository"], nginx["tag"]) == ("docker.io", "library/nginx", "1.25")
    pinned = release.parse_image("ghcr.io/owner/app@sha256:" + "f" * 64)
    assert pinned["digest"].startswith("sha256:")


def test_inspect_remote_reads_revision_label():
    """多架构镜像要按本机架构取那一条，再去读配置里的 commit 标签。"""
    info = release.inspect_remote(IMAGE, _client(_handler()))
    assert info["state"] == "ok"
    assert info["revision"] == COMMIT
    assert info["version"] == "2.3.0"
    assert info["manifest_digest"] == "sha256:" + "9" * 64


def test_inspect_remote_reports_missing_tag():
    info = release.inspect_remote(IMAGE, _client(_handler(status=404)))
    assert info["state"] == "error"
    assert "找不到" in info["error"]


def _snapshot(monkeypatch, tmp_path, **env):
    monkeypatch.setattr(release, "REPO_ROOT", tmp_path)
    for key in (
        "APP_MODE", "APP_IMAGE", "APP_COMMIT", "APP_VERSION", "APP_BUILD_TIME", "APP_UPDATE_HOOK",
        "AIEMPLOYEE_UPDATE_MODE", "AIEMPLOYEE_DATA_DIR", "APP_AUTO_UPDATE",
    ):
        monkeypatch.delenv(key, raising=False)
    # 更新请求目录指向临时目录：本机不该有 /data，也不该碰到真的 updater
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(tmp_path / "update"))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    release.invalidate()
    return release.snapshot()


def _heartbeat(tmp_path) -> Path:
    """updater 活着的样子：往自己的目录里每秒碰一次心跳文件。"""
    folder = tmp_path / "update"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "updater.alive").write_text("2026-12-14T12:00:00+00:00", encoding="utf-8")
    return folder


def test_image_mode_flags_new_image(monkeypatch, tmp_path):
    """镜像里的 commit 和仓库里标签的不同，就算有新版本；容器自己不下手更新。"""
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": "c" * 40, "version": "2.3.0",
        "created": "2026-12-12T03:00:00Z", "digest": "sha256:" + "9" * 64,
    })
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    assert data["mode"] == "image"
    assert data["has_update"] is True
    assert data["updatable"] is False
    assert data["deploy"]["commands"] == ["docker compose pull", "docker compose up -d"]


def test_image_mode_same_commit_is_latest(monkeypatch, tmp_path):
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": COMMIT, "version": "2.2.0",
        "created": "", "digest": "sha256:" + "9" * 64,
    })
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    assert data["has_update"] is False
    assert "最新" in data["note"]


def test_image_mode_registry_unreachable_degrades(monkeypatch, tmp_path):
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "error", "error": "ReadTimeout", "revision": "", "version": "", "created": "", "digest": "",
    })
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    assert data["has_update"] is False
    assert "连不上镜像仓库" in data["note"]


def test_image_update_without_hook_returns_host_commands(monkeypatch, tmp_path):
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {"state": "unknown", "revision": ""})
    result = release.apply("UPDATE")
    assert data["self_update"] is False
    assert result["status"] == "manual"
    assert result["commands"] == ["docker compose pull", "docker compose up -d"]


def test_apply_needs_confirmation(monkeypatch, tmp_path):
    _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE)
    with pytest.raises(ValueError):
        release.apply("update")


def test_sidecar_mode_when_updater_heartbeats(monkeypatch, tmp_path):
    """updater 有心跳，页面才敢出现「立即更新」；没心跳就老实给命令。"""
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": "c" * 40, "version": "2.3.0",
        "created": "", "digest": "sha256:" + "9" * 64,
    })
    _heartbeat(tmp_path)
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    assert data["update_mode"] == "sidecar"
    assert data["self_update"] is True
    assert data["deploy"]["sidecar_alive"] is True
    assert "直接更新" in data["note"]


def test_apply_dispatches_request_and_refuses_double_click(monkeypatch, tmp_path):
    """派单只写文件就返回；第二次点必须被挡住，不能同时跑两遍 pull。"""
    folder = _heartbeat(tmp_path)
    _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)

    first = release.apply("UPDATE", by="web-console")
    assert first["status"] == "dispatched"
    request = json.loads((folder / "request.json").read_text(encoding="utf-8"))
    assert request["id"] == first["id"]
    assert request["by"] == "web-console"

    assert release.apply("UPDATE")["status"] == "busy"


def test_update_status_prefers_pending_files(monkeypatch, tmp_path):
    """文件在不在比上次的状态可信：上一条 done 没盖住新请求。"""
    folder = _heartbeat(tmp_path)
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(folder))
    (folder / "status.json").write_text(json.dumps({"phase": "done", "message": "上次跑完了"}), encoding="utf-8")

    (folder / "request.json").write_text("{}", encoding="utf-8")
    assert release.update_status()["phase"] == "queued"

    (folder / "request.json").unlink()
    (folder / "running.json").write_text("{}", encoding="utf-8")
    assert release.update_status()["phase"] == "running"

    (folder / "running.json").unlink()
    assert release.update_status()["phase"] == "done"


def test_update_status_flags_dead_updater(monkeypatch, tmp_path):
    """状态停在 running 又没有心跳，说明进程没了；不能一直显示「进行中」。"""
    folder = tmp_path / "update"
    folder.mkdir()
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(folder))
    (folder / "status.json").write_text(json.dumps({"phase": "running", "message": "拉取中"}), encoding="utf-8")
    status = release.update_status()
    assert status["phase"] == "failed"
    assert status["alive"] is False


def test_image_mode_surfaces_remote_version_and_time(monkeypatch, tmp_path):
    """点「检查更新」要能看见仓库里那份的版本与构建时间，不只一个 commit。"""
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": COMMIT, "version": "v2.5.0",
        "created": "2026-12-14T12:34:19Z", "digest": "sha256:" + "9" * 64,
    })
    data = _snapshot(
        monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE,
        APP_COMMIT=COMMIT, APP_VERSION="v2.4.0", APP_BUILD_TIME="2026-12-12T03:00:00Z",
    )
    # 当前容器这份：检查更新不该改动它，它是镜像里写死的
    assert data["version"] == "v2.4.0"
    assert data["date"] == "2026-12-12 03:00"
    # 仓库那份：点一次检查就刷新一次
    assert data["remote_version"] == "v2.5.0"
    assert data["remote_date"] == "2026-12-14 12:34"
    # 原始 ISO 一并给出：前端要按访问者时区换算，光有被截断的 UTC 字符串换算不了
    assert data["date_iso"] == "2026-12-12T03:00:00Z"
    assert data["remote_date_iso"] == "2026-12-14T12:34:19Z"


def test_build_time_never_borrows_remote(monkeypatch, tmp_path):
    """镜像里没有构建时间就老实空着，不能拿仓库的时间冒充自己的。"""
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": COMMIT, "version": "v2.5.0",
        "created": "2026-12-14T12:34:19Z", "digest": "sha256:" + "9" * 64,
    })
    data = _snapshot(monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE, APP_COMMIT=COMMIT)
    assert data["date"] == ""
    assert data["remote_date"] == "2026-12-14 12:34"


def test_same_commit_rebuilt_image_counts_as_update(monkeypatch, tmp_path):
    """tag 与 main 指向同一提交却各构建一次：commit 一样，镜像其实换了。

    线上真踩过：明明仓库里有 v2.5.0 的新镜像，页面却说「已是最新」。
    """
    monkeypatch.setattr(release, "remote_image", lambda ref, force=False: {
        "state": "ok", "error": "", "revision": COMMIT, "version": "v2.5.0",
        "created": "2026-12-14T12:34:19Z", "digest": "sha256:" + "9" * 64,
    })
    data = _snapshot(
        monkeypatch, tmp_path, APP_MODE="image", APP_IMAGE=IMAGE,
        APP_COMMIT=COMMIT, APP_VERSION="main", APP_BUILD_TIME="2026-12-14T12:30:02Z",
    )
    assert data["has_update"] is True
    assert data["update_reason"] == "rebuilt"
    assert "重新构建" in data["note"]
