"""资产注册表的跨线程/跨进程写锁。

所有编辑入口最后都会改 07-assets/registry/registry.yaml；没有锁时，两个入口
同时读-改-写会后写覆盖先写，表现为"改技能把专家登记冲掉"。
这里只提供一把锁，调用方仍只写自己那一条登记、仍走 write_guarded 审计。
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_PATH = REPO_ROOT / "07-assets" / "registry" / "registry.yaml"
LOCK_PATH = REGISTRY_PATH.with_name("registry.yaml.lock")


@contextmanager
def registry_lock(timeout: float = 8.0, registry_path: Path | None = None):
    """独占锁住注册表的读-改-写；超时抛 TimeoutError，不让写入口无限等待。"""
    lock_path = (Path(registry_path) if registry_path else REGISTRY_PATH).with_name(
        "registry.yaml.lock"
    )
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+", encoding="utf-8")
    locked = False
    try:
        try:
            import fcntl
        except ImportError:
            fcntl = None
        if fcntl is not None:
            deadline = time.time() + timeout
            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except (BlockingIOError, OSError):
                    if time.time() >= deadline:
                        raise TimeoutError("注册表正在被其他操作修改，请稍后重试")
                    time.sleep(0.05)
        else:
            locked = True
        yield
    finally:
        try:
            if locked:
                try:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except ImportError:
                    pass
        finally:
            fh.close()
