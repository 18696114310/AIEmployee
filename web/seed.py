"""定义层补种：镜像里新增的专家卡、项目、编制、岗位卡，补进已有的卷。

命名卷第一次创建时 Docker 会把镜像里那个目录的内容拷进去，之后就再也不跟镜像
同步了。于是仓库里新加的定义在已有部署上永远不出现——线上就这么少了一整个
comics-studio 项目，连同八个专家、编制卡与岗位卡。

补种的规矩只有一条：**只补卷里没有、而且历史上也没见过的文件**。两个后果是有意的：

- 镜像里的默认值不会覆盖用户在卷里改过的同一份文件（存在即跳过）；
- 用户主动删掉的定义不会在下次重启时复活（删过一次就记进 seen/seeded）。

关掉：环境变量 AIEMPLOYEE_SEED=off。
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Iterable

# 构建时把定义层另存一份到这里：卷挂在 /app 下会盖住镜像内容，只能从这个副本拷
DEFAULTS_DIR = Path(os.getenv("AIEMPLOYEE_DEFAULTS_DIR", "/opt/aiemployee-defaults"))

# 默认值目录 → 容器里的实际路径。output、memory 是运行期产物，不补。
TARGETS: tuple[tuple[str, str], ...] = (
    ("06-experts", "/app/06-experts"),
    ("08-staffing", "/app/08-staffing"),
    ("10-projects", "/app/10-projects"),
    ("07-assets/positions", "/app/07-assets/positions"),
    ("07-assets/sop", "/app/07-assets/sop"),
    ("07-assets/policies", "/app/07-assets/policies"),
    ("07-assets/skills", "/app/07-assets/skills"),
    ("07-assets/registry", "/app/07-assets/registry"),
)


def _state_path() -> Path:
    root = Path(os.getenv("AIEMPLOYEE_DATA_DIR", "/data"))
    return Path(os.getenv("AIEMPLOYEE_SEED_STATE", str(root / "seeded.json")))


def _load_state(path: Path) -> dict[str, list[str]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": [], "seeded": []}
    return {
        "seen": [str(x) for x in raw.get("seen") or []],
        "seeded": [str(x) for x in raw.get("seeded") or []],
    }


def _save_state(path: Path, state: dict[str, list[str]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # 状态存不下顶多下次多扫一遍，不该让服务起不来


def _files(root: Path) -> Iterable[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


def apply(
    defaults: Path | None = None,
    targets: Iterable[tuple[str, str]] = TARGETS,
    state_path: Path | None = None,
) -> list[str]:
    """把缺席的默认文件补进去，返回这次补了哪些（相对路径，便于看日志）。"""
    if os.getenv("AIEMPLOYEE_SEED", "").strip().lower() in ("off", "0", "false", "no"):
        return []
    source = Path(defaults or DEFAULTS_DIR)
    if not source.is_dir():
        return []  # 本机直跑、或镜像没带副本：什么都不做
    state_file = Path(state_path or _state_path())
    state = _load_state(state_file)
    seen, seeded = set(state["seen"]), set(state["seeded"])
    added: list[str] = []

    for folder, mount in targets:
        base = source / folder
        if not base.is_dir():
            continue
        dest_root = Path(mount)
        for path in _files(base):
            rel = f"{folder}/{path.relative_to(base).as_posix()}"
            dest = dest_root / path.relative_to(base)
            if dest.exists():
                seen.add(rel)  # 卷里已有：内容归用户，不覆盖
                continue
            if rel in seen or rel in seeded:
                continue  # 用户删过：不复活
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
            except OSError:
                continue
            seeded.add(rel)
            added.append(rel)

    if added or not state_file.exists():
        _save_state(state_file, {"seen": sorted(seen), "seeded": sorted(seeded)})
    return added


def apply_and_log(log=print) -> list[str]:
    added = apply()
    if added:
        log(f"定义层补种 {len(added)} 个文件：{', '.join(added[:8])}{' …' if len(added) > 8 else ''}")
    return added
