"""岗位卡：把"某个环节要 AI 干什么、能有多大权"从接入方代码里抽出来。

岗位卡住 07-assets/positions/，业务系统只传 payload，问法（question_template）
与放行规则（verdict_rules）都在卡里，所以改一次所有接入方同时生效。

放行规则只支持结构化三段式 {field, op, value}，与 policies/triggers.yaml 同款，
不做表达式语言：好校验，也没有注入面。

与 gate.py 一致按 mtime 缓存，改文件即时生效，不用重启服务。
"""
from __future__ import annotations

import string
from typing import Any

import yaml

from config import REPO_ROOT

POSITIONS_DIR = REPO_ROOT / "07-assets" / "positions"

_cache: dict[str, Any] = {"stamp": "", "items": {}}


def _stamp(files: list) -> str:
    return "|".join(f"{f.name}:{f.stat().st_mtime_ns}" for f in files)


def load_all() -> dict[str, dict[str, Any]]:
    """目录不在或没有卡时返回空表，服务不该因为没岗位而挂。"""
    if not POSITIONS_DIR.exists():
        return {}
    files = sorted(POSITIONS_DIR.glob("*.yaml"))
    current = _stamp(files)
    if _cache["stamp"] != current:
        items: dict[str, dict[str, Any]] = {}
        for path in files:
            spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            pid = str(spec.get("id") or path.stem)
            spec["id"] = pid
            items[pid] = spec
        _cache["stamp"] = current
        _cache["items"] = items
    return _cache["items"]


def get(position_id: str) -> dict[str, Any] | None:
    return load_all().get(position_id)


def summary() -> list[dict[str, Any]]:
    """列表不返回 question_template：问法属于本仓定义，没必要广播。"""
    return [
        {
            "id": pid,
            "name": spec.get("name", ""),
            "project": spec.get("project", ""),
            "dept": spec.get("dept", ""),
            "stage": spec.get("stage", ""),
            "expert": spec.get("expert", ""),
            "authority": spec.get("authority", "suggest"),
        }
        for pid, spec in sorted(load_all().items())
    ]


def stage_matches(pattern: str, stage: str) -> bool:
    """岗位声明的 stage 支持一级通配：order.* 认 order.pre_check。

    只认末尾一个 *，不做正则，避免写卡的人手滑写出难懂的匹配。
    """
    pattern = str(pattern or "")
    stage = str(stage or "")
    if not pattern or not stage:
        return False
    if pattern == stage or pattern == "*":
        return True
    if pattern.endswith(".*"):
        return stage.startswith(pattern[:-1])
    return False


def resolve(values: dict[str, Any], path: str) -> Any:
    """按点取值，取不到给 None。与 triggers.py 的 resolve 同语义。"""
    cur: Any = values
    for part in str(path).split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def render(template: str, values: dict[str, Any]) -> str:
    """填模板里 {payload.x} 这类占位，取不到就原样留着。

    不报错是有意的：缺字段只该降质量，不该让整笔业务卡死。
    """
    if not template:
        return ""
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError:
        return template
    out: list[str] = []
    for literal, field, _spec, _conv in parts:
        out.append(literal)
        if field is None:
            continue
        value = resolve(values, field)
        out.append("{" + field + "}" if value is None else str(value))
    return "".join(out)
