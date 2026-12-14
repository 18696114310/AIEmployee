"""版本信息与更新检查。两种运行形态，对外字段一致，前端只按 mode 决定按钮形态。

镜像模式（容器里跑）：版本来自构建时写进镜像的 APP_* 变量，检查更新问镜像仓库有没有新镜像。
源码模式（本机直接跑 uvicorn）：版本来自 git，检查更新问 git 远端，更新就是快进合并。

镜像模式下容器改不了自己的镜像，真正的 pull + up 由容器外的 updater 做（见
ops/updater/updater.py）。这里只往共享目录写一个请求文件就返回：重建 web 容器时
这条连接必然断，等结果只会等来一个超时，结果得靠前端轮询 update_status。
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION_FALLBACK = "2.0.0"

MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)

_cache: dict[str, Any] = {"at": 0.0, "data": None}
_remote_cache: dict[str, Any] = {"at": 0.0, "ref": "", "data": None}


def _env(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    return raw.strip() if raw and raw.strip() else default


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short_time(raw: str) -> str:
    """镜像标签里是 2026-12-14T12:34:19Z，界面上只留到分钟。"""
    return (raw or "").replace("T", " ").replace("Z", "")[:16]


# ---------- 运行形态 ----------


def mode() -> str:
    """显式变量优先，其次看是不是容器里。"""
    raw = _env("APP_MODE").lower()
    if raw in ("image", "docker"):
        return "image"
    if raw in ("source", "git"):
        return "source"
    if _env("APP_IMAGE") or Path("/.dockerenv").exists():
        return "image"
    return "source"


def _arch() -> str:
    machine = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)


def _platform() -> str:
    return _env("APP_PLATFORM", f"linux/{_arch()}")


# ---------- 更新通道 ----------
# sidecar：同卷里有 updater 在听（compose 起的默认形态）
# hook：外部钩子接管（老办法，保留兼容）
# manual：容器不碰，只把宿主机那两行命令递到手上
UPDATE_MODES = ("sidecar", "hook", "manual")


def update_dir() -> Path:
    """请求与状态都在这个目录：web 写 request，updater 写 status。"""
    explicit = _env("AIEMPLOYEE_UPDATE_DIR")
    if explicit:
        return Path(explicit)
    return Path(_env("AIEMPLOYEE_DATA_DIR", "/data")) / "update"


def updater_alive(ttl: float = 90.0) -> bool:
    """updater 每秒碰一次心跳文件；心跳停了就别把请求递给一个不在的进程。"""
    try:
        return time.time() - (update_dir() / "updater.alive").stat().st_mtime < ttl
    except OSError:
        return False


def update_mode() -> str:
    raw = _env("AIEMPLOYEE_UPDATE_MODE").lower()
    if raw in UPDATE_MODES:
        return raw  # 显式指定以它为准：排障与测试时不必真起一个 updater
    if _env("APP_UPDATE_HOOK"):
        return "hook"
    if mode() == "image" and updater_alive():
        return "sidecar"
    return "manual"


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    """先写临时文件再改名：updater 不会读到半截 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def dispatch(by: str = "") -> dict[str, Any]:
    """把更新交给 updater 就返回，不等它跑完。"""
    folder = update_dir()
    if (folder / "request.json").exists() or (folder / "running.json").exists():
        return {"status": "busy", "message": "上一次更新还没跑完，等它结束再点。"}
    token = uuid.uuid4().hex[:12]
    try:
        _write_json(folder / "request.json", {"id": token, "by": by or "web-console", "at": _now_utc()})
    except OSError as exc:
        return {"status": "error", "message": f"更新请求写不进去：{type(exc).__name__}"}
    invalidate()
    return {
        "status": "dispatched",
        "id": token,
        "restart_required": True,
        "message": "已交给更新进程，正在拉取镜像；容器重建时页面会断开十几秒。",
    }


def update_status() -> dict[str, Any]:
    """文件在不在比状态文件可信：进程被打断时状态会停在 running 上。"""
    folder = update_dir()
    stored = _read_json(folder / "status.json")
    message = str(stored.get("message") or "")
    if (folder / "request.json").exists():
        phase = "queued"
    elif (folder / "running.json").exists():
        phase = "running"
    else:
        phase = str(stored.get("phase") or "idle")
        # 只有状态文件说 running、却既没请求也没心跳，才是真失联
        if phase == "running" and not updater_alive():
            phase = "failed"
            message = "更新进程失联，进度停在半路；看一眼 docker logs aiemployee-updater"
    return {
        "phase": phase,
        "message": message,
        "id": str(stored.get("id") or ""),
        "from_commit": str(stored.get("from_commit") or ""),
        "to_commit": str(stored.get("to_commit") or ""),
        "rolled_back": bool(stored.get("rolled_back")),
        "log": str(stored.get("log") or "")[:600],
        "finished_at": str(stored.get("finished_at") or ""),
        "alive": updater_alive(),
        "checked_at": _now_utc(),
    }


# ---------- 镜像地址解析 ----------


def parse_image(ref: str) -> dict[str, str]:
    """ghcr.io/owner/repo:tag@sha256:... → host / repository / tag / digest。"""
    ref = (ref or "").strip()
    digest = ""
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    tag = "latest"
    head, sep, tail = ref.rpartition(":")
    if sep and "/" not in tail:
        ref, tag = head, tail
    parts = [p for p in ref.split("/") if p]
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        host, repository = parts[0], "/".join(parts[1:])
    else:
        host, repository = "docker.io", ref if "/" in ref else f"library/{ref}"
    if host in ("index.docker.io", "registry-1.docker.io"):
        host = "docker.io"
    return {"host": host, "repository": repository, "tag": tag, "digest": digest}


def _token(client: httpx.Client, host: str, repository: str) -> tuple[str, str]:
    """返回 (token, 实际请求用的 registry 主机)。匿名只读公开镜像即可。"""
    if host == "docker.io":
        token_url, service, api_host = "https://auth.docker.io/token", "registry.docker.io", "registry-1.docker.io"
    elif host == "ghcr.io":
        token_url, service, api_host = "https://ghcr.io/token", "ghcr.io", "ghcr.io"
    else:
        token_url, service, api_host = f"https://{host}/token", host, host
    params = {"scope": f"repository:{repository}:pull", "service": service}
    auth = None
    user, secret = _env("APP_REGISTRY_USER"), _env("APP_REGISTRY_TOKEN")
    if user and secret:
        auth = (user, secret)
    resp = client.get(token_url, params=params, auth=auth)
    resp.raise_for_status()
    body = resp.json()
    return str(body.get("token") or body.get("access_token") or ""), api_host


def _pick_manifest(manifest: dict, client: httpx.Client, api_host: str, repository: str, headers: dict) -> dict:
    """多架构镜像取本机架构那一条，再单独拉它的 manifest。"""
    if "manifests" not in manifest:
        return manifest
    want = _platform()
    candidate = None
    for item in manifest.get("manifests", []):
        plat = item.get("platform") or {}
        if f"{plat.get('os')}/{plat.get('architecture')}" == want:
            candidate = item
            break
    if candidate is None:
        for item in manifest.get("manifests", []):
            arch = (item.get("platform") or {}).get("architecture")
            if arch and arch == _arch():
                candidate = item
                break
    if candidate is None:
        raise RuntimeError(f"镜像里没有 {want} 架构")
    digest = candidate.get("digest", "")
    resp = client.get(f"https://{api_host}/v2/{repository}/manifests/{digest}", headers=headers)
    resp.raise_for_status()
    return resp.json()


def inspect_remote(ref: str, client: httpx.Client) -> dict[str, Any]:
    """问仓库：这个 tag 现在的镜像是什么。只用标签里的 commit 做对比，不下载层。"""
    parsed = parse_image(ref)
    token, api_host = _token(client, parsed["host"], parsed["repository"])
    headers = {"Accept": MANIFEST_TYPES}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    tag = parsed["digest"] or parsed["tag"]
    resp = client.get(f"https://{api_host}/v2/{parsed['repository']}/manifests/{tag}", headers=headers)
    if resp.status_code == 404:
        return {"state": "error", "error": f"仓库里找不到 {tag}", "revision": "", "version": "", "created": "", "digest": ""}
    resp.raise_for_status()
    digest = resp.headers.get("Docker-Content-Digest", "")
    manifest = _pick_manifest(resp.json(), client, api_host, parsed["repository"], headers)
    config = manifest.get("config") or {}
    labels: dict[str, str] = {}
    config_digest = config.get("digest", "")
    if config_digest:
        blob = client.get(f"https://{api_host}/v2/{parsed['repository']}/blobs/{config_digest}", headers=headers)
        if blob.status_code == 200:
            labels = ((blob.json().get("config") or {}).get("Labels") or {})
    return {
        "state": "ok",
        "error": "",
        "revision": labels.get("org.opencontainers.image.revision", ""),
        "version": labels.get("org.opencontainers.image.version", ""),
        "created": labels.get("org.opencontainers.image.created", ""),
        "digest": digest,
        "manifest_digest": digest,
        "config_digest": config_digest,
    }


def remote_image(ref: str, force: bool = False) -> dict[str, Any]:
    """带缓存地问仓库，避免每次进设置页都打网络。"""
    now = time.monotonic()
    cached = _remote_cache.get("data")
    if not force and cached and cached.get("ref") == ref and now - float(_remote_cache.get("at") or 0) < 60:
        return cached["value"]
    result: dict[str, Any]
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            result = inspect_remote(ref, client)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        hint = "私有镜像，需要在 .env 里配 APP_REGISTRY_USER / APP_REGISTRY_TOKEN" if code in (401, 403) else f"仓库返回 {code}"
        result = {"state": "error", "error": hint, "revision": "", "version": "", "created": "", "digest": ""}
    except Exception as exc:  # 网络失败不该让设置页崩掉
        result = {"state": "error", "error": f"{type(exc).__name__}: {exc}"[:200], "revision": "", "version": "", "created": "", "digest": ""}
    _remote_cache["at"] = now
    _remote_cache["data"] = {"ref": ref, "value": result}
    return result


# ---------- 源码模式：git ----------


def _git(*args: str, timeout: int = 8) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
        # 不 strip：`git status --porcelain` 行首空格是格式的一部分，去掉会把路径切歪
        return proc.returncode, proc.stdout or ""
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


_git_probe: dict[str, Any] = {"at": 0.0, "value": ""}


def _is_sha(text: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{40}", text.strip()))


def _remote_head_cached(force: bool = False) -> str:
    """只认 40 位十六进制。超时/被拦住时 git 会吐一段错误文本，不能当成远端提交号。"""
    now = time.monotonic()
    if not force and now - float(_git_probe["at"]) < 30 and _git_probe["value"]:
        return str(_git_probe["value"])
    _, out = _git("ls-remote", "origin", "HEAD", timeout=15)
    out = out.strip()
    head = out.split()[0] if out else ""
    value = head if _is_sha(head) else ""
    _git_probe["at"] = now
    _git_probe["value"] = value  # 失败也记，避免每次进页面都重新等一次超时
    return value


# ---------- 对外 ----------


def _image_snapshot(force: bool) -> dict[str, Any]:
    ref = _env("APP_IMAGE")
    commit = _env("APP_COMMIT")
    version = _env("APP_VERSION", VERSION_FALLBACK)
    build_time = _env("APP_BUILD_TIME")
    remote = remote_image(ref, force=force) if ref else {
        "state": "unknown", "error": "没有配置 APP_IMAGE，无法检查新镜像",
        "revision": "", "version": "", "created": "", "digest": "",
    }
    remote_commit = remote.get("revision", "")
    remote_created = remote.get("created", "")
    local_digest = _env("APP_IMAGE_DIGEST")

    if remote_commit and commit:
        commit_moved = remote_commit != commit and not remote_commit.startswith(commit)
    elif remote.get("manifest_digest") and local_digest:
        commit_moved = remote["manifest_digest"] != local_digest
    else:
        commit_moved = False
    # 同一提交重新构建：commit 标签一样，但构建时间不同，仓库里的镜像其实换了。
    # 只比 commit 会漏掉「tag 和 main 指向同一提交、却各自构建一次」这种常见情况。
    rebuilt = bool(remote_created and build_time and remote_created != build_time)
    has_update = commit_moved or rebuilt

    target = update_mode()
    alive = updater_alive()
    if commit_moved:
        state_text = f"仓库里有新提交 {remote_commit[:7]}。"
    elif rebuilt:
        state_text = f"仓库里同一提交重新构建过镜像（{_short_time(remote_created)}）。"
    elif remote.get("state") == "error":
        state_text = "暂时连不上镜像仓库，无法判断是否有新版本。"
    else:
        state_text = "当前镜像已是最新。"
    if has_update and target == "sidecar":
        state_text += "可以在控制台直接更新。"
    return {
        "mode": "image",
        "version": version,
        "commit": (commit[:7] if commit else "unknown"),
        "full_commit": commit,
        "subject": remote.get("version", "") or "镜像构建",
        # 当前容器这份镜像的构建时间：来自镜像里的构建变量，检查更新当然改不动它
        "date": _short_time(build_time),
        # 构建时间本质是 UTC（CI 写的是 Z），前端按访问者时区再换算一次；
        # 只给 "2026-12-14 12:44" 这种没有时区的字符串，会跟本机时钟差 8 小时，看着像镜像过期
        "date_iso": build_time,
        # 仓库里 latest 那份镜像的版本 / 构建时间：点「检查更新」才刷新
        "remote_version": remote.get("version", ""),
        "remote_date": _short_time(remote_created),
        "remote_date_iso": remote_created,
        "update_reason": "commit" if commit_moved else ("rebuilt" if rebuilt else (
            "none" if remote.get("state") == "ok" else "unknown")),
        "branch": _env("APP_CHANNEL", "latest"),
        "remote": ref or "未配置 APP_IMAGE",
        "remote_commit": remote_commit[:7],
        "has_update": has_update,
        "updatable": False,
        "self_update": target in ("sidecar", "hook"),
        "update_mode": target,
        "dirty": 0,
        "dirty_files": [],
        "deploy": {
            "auto_update": _env("APP_AUTO_UPDATE") in ("1", "true", "yes"),
            "update_mode": target,
            "sidecar_alive": alive,
            "commands": ["docker compose pull", "docker compose up -d"],
        },
        "remote_state": remote.get("state", "unknown"),
        "remote_error": remote.get("error", ""),
        "note": state_text,
        "checked_at": _now_utc(),
    }


def _source_snapshot(force: bool) -> dict[str, Any]:
    code, commit = _git("rev-parse", "HEAD")
    commit = commit.strip()
    _, short = _git("rev-parse", "--short", "HEAD")
    _, subject = _git("log", "-1", "--format=%s")
    _, date = _git("log", "-1", "--format=%ad", "--date=short")
    _, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    _, status = _git("status", "--porcelain")
    _, remote = _git("remote", "get-url", "origin")
    dirty_files = [line[3:] for line in status.splitlines() if line.strip()]
    remote_commit = _remote_head_cached(force=force)
    has_update = bool(remote_commit and commit and remote_commit != commit)
    return {
        "mode": "source",
        "version": _env("APP_VERSION", VERSION_FALLBACK),
        "commit": short.strip() or "unknown",
        "full_commit": commit if code == 0 else "",
        "subject": subject.strip(),
        "date": date.strip(),
        "branch": branch.strip(),
        "remote": remote.strip(),
        "remote_commit": remote_commit[:8],
        "has_update": has_update,
        "updatable": has_update and not dirty_files,
        "self_update": False,
        "dirty": len(dirty_files),
        "dirty_files": dirty_files[:8],
        "deploy": {"auto_update": False, "commands": []},
        "remote_state": "ok" if remote_commit else "unknown",
        "note": (
            "远端有新提交。" if has_update
            else ("已是最新版本。" if remote_commit else "暂时连不上远端，无法判断是否有新版本。")
        ),
        "checked_at": _now_utc(),
    }


def snapshot(force: bool = False) -> dict[str, Any]:
    """整包缓存 60 秒：进设置页秒开，点「检查更新」才付真实网络代价。"""
    now = time.monotonic()
    cached = _cache.get("data")
    if not force and cached and now - float(_cache["at"]) < 60:
        return cached
    data = _image_snapshot(force) if mode() == "image" else _source_snapshot(force)
    _cache["at"] = now
    _cache["data"] = data
    return data


def apply(confirm: str, by: str = "") -> dict[str, Any]:
    """执行更新。源码模式快进合并；镜像模式交给 updater / 钩子 / 手工命令。"""
    if str(confirm) != "UPDATE":
        raise ValueError("CONFIRM_REQUIRED")

    if mode() == "image":
        target = update_mode()
        if target == "sidecar":
            # 只写请求就返回：重建 web 容器时这次请求注定断在半路
            return dispatch(by)
        if target != "hook":
            return {
                "status": "manual",
                "message": "容器改不了自己的镜像，也没找到更新进程，请在宿主机执行下面的命令。",
                "commands": ["docker compose pull", "docker compose up -d"],
            }
        hook = _env("APP_UPDATE_HOOK")
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(hook, json={"action": "pull-and-up"})
            if resp.status_code >= 400:
                return {"status": "error", "message": f"更新钩子返回 {resp.status_code}: {resp.text[:200]}"}
        except Exception as exc:
            return {"status": "error", "message": f"更新钩子调不通：{type(exc).__name__}"}
        invalidate()
        return {"status": "ok", "message": "已通知宿主机拉取新镜像，容器会在重启后生效。", "restart_required": True}

    _, status = _git("status", "--porcelain")
    if status.strip():
        return {
            "status": "blocked",
            "message": "本地有未提交改动，请先提交或推送，再执行更新",
            "files": [line[3:] for line in status.splitlines()[:8]],
        }
    code, out = _git("pull", "--ff-only", timeout=30)
    if code != 0:
        return {"status": "error", "message": out[:500]}
    invalidate()
    return {"status": "ok", "message": out[:500], "restart_required": True}


def invalidate() -> None:
    _cache["data"] = None
    _cache["at"] = 0.0
    _remote_cache["data"] = None
    _remote_cache["at"] = 0.0
    _git_probe["value"] = ""
    _git_probe["at"] = 0.0
