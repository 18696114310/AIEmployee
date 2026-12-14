"""部门清单的唯一读取入口。

定义在 `07-assets/registry/departments.yaml`，本模块只负责读、缓存、兜底。
放在治理层是因为三个消费方都把它加进了 sys.path：网关、编制写通道、项目接入工具。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PATH = REPO_ROOT / "07-assets" / "registry" / "departments.yaml"

# 文件丢了也要能用：五个标准部门是 03-naming 里写死的 id，不依赖内容。
_FALLBACK = [
    {"id": "gm", "name": "总经办", "role": "统筹 · 决策支持"},
    {"id": "general", "name": "综合部", "role": "行政 · 综合保障"},
    {"id": "market", "name": "市场部", "role": "市场 · 客户拓展"},
    {"id": "product", "name": "产品部", "role": "产品 · 需求定义"},
    {"id": "rd", "name": "研发部", "role": "研发 · 技术交付"},
]

_cache: tuple[float, list[dict[str, str]]] | None = None


def load() -> list[dict[str, str]]:
    """[{id, name, role}]，按 yaml 里的顺序。按 mtime 缓存，改文件不用重启。"""
    global _cache
    try:
        stamp = PATH.stat().st_mtime
    except OSError:
        return [dict(d) for d in _FALLBACK]
    if _cache and _cache[0] == stamp:
        return [dict(d) for d in _cache[1]]
    try:
        raw = yaml.safe_load(PATH.read_text(encoding="utf-8")) or {}
        rows = [
            {
                "id": str(d.get("id") or "").strip(),
                "name": str(d.get("name") or d.get("id") or "").strip(),
                "role": str(d.get("role") or "").strip(),
            }
            for d in (raw.get("departments") or [])
            if isinstance(d, dict) and str(d.get("id") or "").strip()
        ]
    except (OSError, yaml.YAMLError):
        rows = []
    if not rows:
        rows = [dict(d) for d in _FALLBACK]
    _cache = (stamp, rows)
    return [dict(d) for d in rows]


def ids() -> list[str]:
    return [d["id"] for d in load()]


def names() -> dict[str, str]:
    """{id: 中文名}，给只认 id 的旧调用方兜一层。"""
    return {d["id"]: d["name"] for d in load()}


def describe() -> list[dict[str, Any]]:
    return load()
