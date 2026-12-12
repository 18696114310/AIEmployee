"""版本信息与更新检查。两种运行形态，对外字段一致，前端只按 mode 决定按钮形态。

镜像模式（容器里跑）：版本来自构建时写进镜像的 APP_* 变量，检查更新问镜像仓库有没有新镜像。
源码模式（本机直接跑 uvicorn）：版本来自 git，检查更新问 git 远端，更新就是快进合并。

镜像模式下容器改不了自己的镜像，所以「更新」只能在宿主机执行 pull + up。
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import time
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
    remote = remote_image(ref, force=force) if ref else {
        "state": "unknown", "error": "没有配置 APP_IMAGE，无法检查新镜像",
        "revision": "", "version": "", "created": "", "digest": "",
    }
    remote_commit = remote.get("revision", "")
    local_digest = _env("APP_IMAGE_DIGEST")
    if remote_commit and commit:
        has_update = remote_commit != commit and not remote_commit.startswith(commit)
    elif remote.get("manifest_digest") and local_digest:
        has_update = remote["manifest_digest"] != local_digest
    else:
        has_update = False
    hook = _env("APP_UPDATE_HOOK")
    if has_update:
        state_text = f"仓库里有新镜像 {remote_commit[:8] or remote.get('digest', '')[:12] or '（无版本标签）'}。"
    elif remote.get("state") == "error":
        state_text = "暂时连不上镜像仓库，无法判断是否有新版本。"
    else:
        state_text = "当前镜像已是最新。"
    return {
        "mode": "image",
        "version": version,
        "commit": (commit[:7] if commit else "unknown"),
        "full_commit": commit,
        "subject": remote.get("version", "") or "镜像构建",
        "date": (_env("APP_BUILD_TIME") or remote.get("created", "")).replace("T", " ")[:16],
        "branch": _env("APP_CHANNEL", "latest"),
        "remote": ref or "未配置 APP_IMAGE",
        "remote_commit": remote_commit[:8],
        "has_update": has_update,
        "updatable": False,
        "self_update": bool(hook),
        "dirty": 0,
        "dirty_files": [],
        "deploy": {
            "auto_update": _env("APP_AUTO_UPDATE") in ("1", "true", "yes"),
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


def apply(confirm: str) -> dict[str, Any]:
    """执行更新。源码模式快进合并；镜像模式交回宿主机（或调用已配置的更新钩子）。"""
    if str(confirm) != "UPDATE":
        raise ValueError("CONFIRM_REQUIRED")

    if mode() == "image":
        hook = _env("APP_UPDATE_HOOK")
        if not hook:
            return {
                "status": "manual",
                "message": "容器改不了自己的镜像，请在宿主机执行下面的命令。",
                "commands": ["docker compose pull", "docker compose up -d"],
            }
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
