"""宿主机侧的更新执行者：容器换不掉自己的镜像，这件事只能由容器外的进程做。

之所以要单开一个容器而不是让 web 自己动手：

- `up -d` 重建 web 容器时会把发出请求的那个进程一起杀掉，所以「点一下等结果」
  在同步 HTTP 里必然断线，更新只能异步派单 + 前端轮询；
- 只有这个容器挂 docker.sock，web 进程拿不到宿主机权限。

通信只用文件，不开端口：web 往 data 卷写 request.json，这里取走执行，
把过程写进 status.json。同卷路径见 docker-compose.yml 的 UPDATE_DIR。

轮询、拉取、重建、健康检查、回滚，就是一个把宿主机上原本要手敲的两行命令
（docker compose pull / up -d）包成可控状态机的循环。
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

UPDATE_DIR = Path(os.getenv("UPDATE_DIR", "/data/update"))
COMPOSE_DIR = Path(os.getenv("COMPOSE_DIR", "/proj"))
COMPOSE_FILE = COMPOSE_DIR / "docker-compose.yml"
PROJECT = os.getenv("UPDATE_PROJECT", "aiemployee")
SERVICES = (os.getenv("UPDATE_SERVICES") or "web expert").split()
WEB_CONTAINER = os.getenv("WEB_CONTAINER", "aiemployee-web")
HEALTH_TIMEOUT = int(os.getenv("UPDATE_HEALTH_TIMEOUT", "120"))
IMAGE_REF = os.getenv("IMAGE_REF", "")
REVISION_LABEL = "org.opencontainers.image.revision"

REQUEST = UPDATE_DIR / "request.json"
RUNNING = UPDATE_DIR / "running.json"
STATUS = UPDATE_DIR / "status.json"
ALIVE = UPDATE_DIR / "updater.alive"

# 起进程的间隔：手动触发以外的定时跟新，0 表示只被动等请求
AUTO_INTERVAL = int(os.getenv("AUTO_INTERVAL", "0") or 0)
if AUTO_INTERVAL <= 0 and os.getenv("APP_AUTO_UPDATE", "").strip().lower() in ("1", "true", "yes"):
    AUTO_INTERVAL = 600

TERMINAL = ("done", "current", "failed")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(message: str) -> None:
    """进 docker logs；排查更新失败时不用登进去翻文件。"""
    print(f"[updater {now()}] {message}", flush=True)


def tail(text: str, limit: int = 300) -> str:
    """docker 的输出又长又带换行，塞进状态文件只会把界面撑坏。"""
    flat = " ".join((text or "").split())
    return flat[-limit:]


# ---------- 文件通道 ----------


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)  # 同一文件系统内原子替换：web 不会读到半截 JSON


def write_status(**fields) -> None:
    data: dict = {}
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        data = {}
    data.update(fields)
    data["updated_at"] = now()
    try:
        _atomic_write(STATUS, json.dumps(data, ensure_ascii=False))
    except OSError as exc:  # 卷写不进去也不该让循环停掉
        log(f"状态写不进去：{exc}")


def phase(name: str, **fields) -> None:
    write_status(phase=name, **fields)
    touch(ALIVE)  # 拉得慢的时候心跳也不能停，否则页面会以为进程没了
    message = fields.get("message")
    if message:
        log(f"{name}: {message}")


def ensure_dir() -> None:
    """目录得让 web 写得进来：那边是 uid 10001，这边是 root。"""
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(UPDATE_DIR, 0o777)
    except OSError as exc:
        log(f"目录权限没设上：{exc}")


def touch(path: Path) -> None:
    try:
        path.write_text(now(), encoding="utf-8")
    except OSError:
        pass


def take_request() -> dict | None:
    """取走请求：原子重命名既当锁又当交接，两个人同时点也只会跑一次。"""
    if not REQUEST.exists():
        return None
    try:
        os.replace(REQUEST, RUNNING)
    except OSError:
        return None
    try:
        return json.loads(RUNNING.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {"id": "", "malformed": True}


def drop_running() -> None:
    try:
        RUNNING.unlink()
    except OSError:
        pass


# ---------- docker ----------


def run(*args: str, timeout: int = 600, env: dict | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(COMPOSE_DIR) if COMPOSE_DIR.is_dir() else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env={**os.environ, **(env or {})},
        )
    except FileNotFoundError:
        return 127, "容器里没有 docker 命令"
    except subprocess.SubprocessError as exc:
        return 124, f"{type(exc).__name__}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def compose_files() -> list[Path]:
    """宿主机那份 compose 会自动带上 override，这里用 -f 指定就得自己补齐。

    少带一个 override 的后果不是报错而是「静默建错容器」：web 少一个挂载、
    expert 的探针探错端口。所以按 compose 自己的规则找一遍。
    """
    files = [COMPOSE_FILE]
    for name in ("docker-compose.override.yml", "docker-compose.override.yaml"):
        extra = COMPOSE_DIR / name
        if extra.exists():
            files.append(extra)
            break
    return files


def compose(*args: str, timeout: int = 900, env: dict | None = None) -> tuple[int, str]:
    command = ["docker", "compose"]
    for path in compose_files():
        command += ["-f", str(path)]
    command += ["-p", PROJECT, *args]
    return run(*command, timeout=timeout, env=env)


def image_name(container: str) -> str:
    code, out = run("docker", "inspect", "-f", "{{.Config.Image}}", container, timeout=30)
    return out.strip() if code == 0 else ""


def image_id(ref: str) -> str:
    if not ref:
        return ""
    code, out = run("docker", "image", "inspect", "-f", "{{.Id}}", ref, timeout=30)
    return out.strip() if code == 0 else ""


def image_label(ref: str, name: str) -> str:
    if not ref:
        return ""
    template = '{{index .Config.Labels "' + name + '"}}'
    code, out = run("docker", "image", "inspect", "-f", template, ref, timeout=30)
    value = out.strip() if code == 0 else ""
    return "" if value in ("", "<no value>") else value


def container_state(container: str) -> str:
    template = "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}"
    code, out = run("docker", "inspect", "-f", template, container, timeout=20)
    return out.strip() if code == 0 else ""


def wait_healthy(container: str, timeout: int) -> tuple[bool, str]:
    """判新容器到底起没起来：不健康就回滚，别把一个坏版本留在线上。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = container_state(container)
        if state == "healthy":
            return True, state
        if state == "running":  # 没配 healthcheck 的服务，跑起来就算过
            time.sleep(3)
            state = container_state(container)
            return state in ("running", "healthy"), state
        if state == "unhealthy":
            return False, state
        time.sleep(2)
    return False, container_state(container) or "unknown"


def docker_login(ref: str) -> None:
    """私有镜像：复用控制台检查更新用的那对凭据，不另开一套。"""
    user, token = os.getenv("APP_REGISTRY_USER", ""), os.getenv("APP_REGISTRY_TOKEN", "")
    if not (user and token) or "/" not in ref:
        return
    host = os.getenv("APP_REGISTRY_HOST", "") or ref.split("/", 1)[0]
    try:
        proc = subprocess.run(
            ["docker", "login", host, "-u", user, "--password-stdin"],
            input=token, text=True, capture_output=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"登录 {host} 失败：{type(exc).__name__}")
        return
    log(f"登录 {host}：{'成功' if proc.returncode == 0 else tail(proc.stderr or proc.stdout, 120)}")


def rollback(old_id: str) -> bool:
    """把 tag 指回旧镜像再重建；失败也只是回到「新镜像不健康」，不会更糟。"""
    if not old_id or not IMAGE_REF:
        return False
    code, out = run("docker", "tag", old_id, IMAGE_REF, timeout=60)
    if code != 0:
        log(f"回滚失败，标签打不回去：{tail(out, 160)}")
        return False
    code, out = compose("up", "-d", "--no-deps", "--force-recreate", *SERVICES, env={"AIEMPLOYEE_IMAGE": IMAGE_REF})
    if code != 0:
        log(f"回滚重建失败：{tail(out, 160)}")
        return False
    log("已回滚到更新前的镜像")
    return True


# ---------- 一次完整更新 ----------


def perform(request: dict) -> None:
    rid = str(request.get("id") or "")
    ref = IMAGE_REF or image_name(WEB_CONTAINER)
    phase(
        "running",
        id=rid,
        auto=bool(request.get("auto")),
        message="开始拉取镜像",
        started_at=now(),
        finished_at="",
        rolled_back=False,
        image=ref,
        from_commit=image_label(ref, REVISION_LABEL),
        to_commit="",
    )

    old_id = image_id(ref)
    docker_login(ref)

    code, out = compose("pull", *SERVICES)
    write_status(log=tail(out, 600))
    if code != 0:
        phase("failed", message=f"拉取失败：{tail(out, 200)}", finished_at=now())
        return

    new_id = image_id(ref)
    if old_id and new_id and old_id == new_id:
        phase("current", message="仓库里没有新镜像，容器没动", finished_at=now())
        return

    phase("running", message="镜像已更新，正在重建容器")
    code, out = compose("up", "-d", "--no-deps", *SERVICES)
    write_status(log=tail(out, 600))
    if code != 0:
        phase("failed", message=f"重建失败：{tail(out, 200)}", finished_at=now())
        return

    phase("running", message="等待容器健康检查")
    ok, state = wait_healthy(WEB_CONTAINER, HEALTH_TIMEOUT)
    if not ok:
        rolled = rollback(old_id)
        phase(
            "failed",
            message=f"新容器没起来（{state}），" + ("已回滚到更新前的镜像" if rolled else "回滚也失败了，需手工处理"),
            rolled_back=rolled,
            finished_at=now(),
        )
        return

    phase(
        "done",
        message="已更新，正在使用新镜像",
        to_commit=image_label(ref, REVISION_LABEL),
        finished_at=now(),
    )


def main() -> None:
    ensure_dir()
    # 上一轮跑到一半容器就被重启（宿主机重启、docker kill）：不能让它一直挂着装忙
    if RUNNING.exists():
        write_status(phase="failed", message="上一次更新被中断（更新进程重启过）", finished_at=now())
        drop_running()

    code, out = run("docker", "compose", "version", timeout=30)
    if code != 0:
        log(f"docker CLI 用不了（{tail(out, 120)}）：compose 里要把宿主机的 /usr/bin/docker 与 cli-plugins 挂进来")
    log(f"待命：{UPDATE_DIR} · 服务 {' '.join(SERVICES)} · 定时 {AUTO_INTERVAL}s")

    last_auto = 0.0
    last_beat = 0.0
    while True:
        if time.monotonic() - last_beat >= 15:  # 一秒一次写盘没必要，90 秒的 TTL 容得下
            last_beat = time.monotonic()
            touch(ALIVE)
        request = take_request()
        if request is None and AUTO_INTERVAL > 0 and time.monotonic() - last_auto >= AUTO_INTERVAL:
            last_auto = time.monotonic()
            request = {"id": "auto", "auto": True}
        if request is None:
            time.sleep(1)
            continue
        try:
            perform(request)
        except Exception as exc:  # 一次崩掉不能让循环退出，否则只能重启容器
            phase("failed", message=f"更新进程异常：{type(exc).__name__}: {exc}"[:200], finished_at=now())
        finally:
            drop_running()


if __name__ == "__main__":
    main()
