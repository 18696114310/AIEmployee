"""定义层补种：镜像里的专家卡、项目、编制、岗位卡，补进已有的卷；改过的默认值也跟着走。

命名卷第一次创建时 Docker 会把镜像里那个目录的内容拷进去，之后就再也不跟镜像
同步了。于是仓库里新加的定义在已有部署上永远不出现——线上就这么少了一整个
comics-studio 项目，连同八个专家、编制卡与岗位卡。

规矩三条，都是为了让「仓库是唯一真源」在运行时不走样：

- **卷里没有、历史上也没见过** → 补进来；
- **补过之后没人动过** → 镜像里的默认值改了就跟（记指纹，比对得上才覆盖）；
- **有人改过或者本来就存在** → 归用户，此后一律不碰，只在与镜像不一致时提一次。

关掉：环境变量 AIEMPLOYEE_SEED=off。
"""

from __future__ import annotations

import hashlib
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

# 索引类文件：内容是「磁盘上有什么」的派生结果，只许补缺，不许删改。
# registry.yaml 由各个写入方追加条目维护，镜像里新增的资产不会自己进卷——
# 线上就少过 13 条（8 个漫画专家 + 4 张岗位卡），后果是设置部长报「未登记」。
DERIVED = ("07-assets/registry/registry.yaml",)


def _state_path() -> Path:
    root = Path(os.getenv("AIEMPLOYEE_DATA_DIR", "/data"))
    return Path(os.getenv("AIEMPLOYEE_SEED_STATE", str(root / "seeded.json")))


def _load_state(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seen": [], "seeded": [], "hashes": {}, "owned": []}
    return {
        "seen": [str(x) for x in raw.get("seen") or []],
        "seeded": [str(x) for x in raw.get("seeded") or []],
        "hashes": {str(k): str(v) for k, v in (raw.get("hashes") or {}).items()},
        "owned": [str(x) for x in raw.get("owned") or []],
    }


def _save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # 状态存不下顶多下次多扫一遍，不该让服务起不来


def _files(root: Path) -> Iterable[Path]:
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


def _hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _id_blocks(text: str) -> dict[str, str]:
    """按 `- id:` 把注册表切成 {id: 原文块}，用于只增不改地合并。"""
    out: dict[str, str] = {}
    current, buf = "", []

    def flush() -> None:
        if current:
            out[current] = "".join(buf)

    for line in text.splitlines(keepends=True):
        if line.startswith("- id: "):
            flush()
            current = line[len("- id: ") :].strip()
            buf = [line]
        elif current:
            buf.append(line)
    flush()
    return out


def _merge_index(source: Path, dest: Path) -> list[str]:
    """把镜像里有、卷里没有的条目补进索引；已有条目一字不动。"""
    try:
        src = _id_blocks(source.read_text(encoding="utf-8"))
        text = dest.read_text(encoding="utf-8")
    except OSError:
        return []
    have = _id_blocks(text)
    missing = [i for i in src if i not in have]
    if not missing:
        return []
    merged = text if text.endswith("\n") else text + "\n"
    for item in missing:
        block = src[item]
        merged += block if block.endswith("\n") else block + "\n"
    try:
        dest.write_text(merged, encoding="utf-8")
    except OSError:
        return []
    return missing


def apply(
    defaults: Path | None = None,
    targets: Iterable[tuple[str, str]] = TARGETS,
    state_path: Path | None = None,
    report: dict | None = None,
) -> list[str]:
    """补缺席的默认文件；跟住没人动过的默认值。返回这次新补了哪些。

    report 传一个 dict 进来，会填三类路径：
    `followed`（默认值变了、跟着更新）、`drifted`（与镜像不一致且不归我们管）。
    """
    out = report if report is not None else {}
    out.setdefault("followed", [])
    out.setdefault("drifted", [])
    out.setdefault("merged", [])
    if os.getenv("AIEMPLOYEE_SEED", "").strip().lower() in ("off", "0", "false", "no"):
        return []
    source = Path(defaults or DEFAULTS_DIR)
    if not source.is_dir():
        return []  # 本机直跑、或镜像没带副本：什么都不做
    state_file = Path(state_path or _state_path())
    state = _load_state(state_file)
    seen, seeded = set(state["seen"]), set(state["seeded"])
    hashes: dict[str, str] = state["hashes"]
    owned = set(state["owned"])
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
                seen.add(rel)
                if rel in DERIVED:
                    # 索引只补缺：卷里已有哪条就不动哪条，人在上面追加的条目也不会丢
                    missing = _merge_index(path, dest)
                    if missing:
                        out["merged"].append(rel)
                    continue
                if rel in owned:
                    continue  # 归用户：不看、不报、不碰
                current, incoming = _hash(dest), _hash(path)
                tracked = hashes.get(rel)
                if tracked and current == tracked and incoming and incoming != tracked:
                    # 上次补进去之后没人动过，镜像里的默认值变了：跟着仓库走
                    try:
                        shutil.copy2(path, dest)
                    except OSError:
                        continue
                    hashes[rel] = incoming
                    out["followed"].append(rel)
                elif tracked and current != tracked:
                    # 人改过：此后归用户，取掉指纹，免得下次被默认值盖掉
                    hashes.pop(rel, None)
                    owned.add(rel)
                    if incoming and current != incoming:
                        out["drifted"].append(rel)
                elif not tracked:
                    if current == incoming:
                        hashes[rel] = incoming  # 与当前镜像一致，从现在起跟踪
                    else:
                        # 第一次见、又没有指纹：可能是用户改的，也可能是上个镜像的旧版。
                        # 分不清就不动，记一次差异让人知道。
                        owned.add(rel)
                        out["drifted"].append(rel)
                continue
            if rel in seen or rel in seeded:
                continue  # 用户删过：不复活
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
            except OSError:
                continue
            seeded.add(rel)
            hashes[rel] = _hash(dest) or _hash(path)
            added.append(rel)

    if added or out["followed"] or out["drifted"] or out["merged"] or not state_file.exists():
        _save_state(
            state_file,
            {
                "seen": sorted(seen),
                "seeded": sorted(seeded),
                "hashes": hashes,
                "owned": sorted(owned),
            },
        )
    return added


def apply_and_log(log=print) -> list[str]:
    report: dict = {}
    added = apply(report=report)
    if added:
        log(f"定义层补种 {len(added)} 个文件：{', '.join(added[:8])}{' …' if len(added) > 8 else ''}")
    followed = report.get("followed") or []
    if followed:
        log(f"定义层跟随镜像更新 {len(followed)} 个文件：{', '.join(followed[:8])}{' …' if len(followed) > 8 else ''}")
    merged = report.get("merged") or []
    if merged:
        log(f"资产索引补齐条目：{', '.join(merged)}")
    drifted = report.get("drifted") or []
    if drifted:
        # 只报一次：这说明卷里的内容与镜像不同，可能是人改的，也可能是旧镜像留下的。
        # 不覆盖是有意的——仓库不该悄悄改掉有人在用的定义。
        log(f"定义层与镜像不一致 {len(drifted)} 个文件（未覆盖，如需以仓库为准请手工同步）：{', '.join(drifted[:8])}")
    return added
