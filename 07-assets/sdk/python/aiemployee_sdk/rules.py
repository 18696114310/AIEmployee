"""规则求值：把岗位卡里的 verdict_rules 算成 pass / review / block。

条件只支持结构化三段式 {field, op, value}，与 07-assets/policies/triggers.yaml
同一套语义（resolve / compare 逻辑从这里复制，不 import 服务端代码——SDK 要能独立分发）。
不做表达式语言，所以没有注入面，也没有"规则写错却悄悄成立"的情况。

判定顺序 block → review → pass，第一条命中即返回；缺字段一律不命中（不成立），
所以规则写漏字段只会少拦，不会误拦。
"""
from __future__ import annotations

from typing import Any

ALLOWED_OPS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "contains")

# 顺序即优先级。verdict_rules 里没写的判定直接跳过。
ORDER = ("block", "review")


def resolve(values: dict[str, Any], path: str) -> Any:
    """按点取值，取不到给 None。"""
    cur: Any = values
    for part in str(path).split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def compare(op: str, left: Any, right: Any) -> bool:
    if op not in ALLOWED_OPS:
        return False
    if op == "eq":
        # 0.8 与 "0.8" 视为相等：yaml 里写数字还是字符串不该改变结论。
        return left == right or (left is not None and str(left) == str(right))
    if op == "neq":
        return not compare("eq", left, right)
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _num(left), _num(right)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "in":
        return isinstance(right, (list, tuple, set, str)) and left in right
    if op == "contains":
        return isinstance(left, (list, tuple, set, str)) and right in left
    return False


def _conditions(group: Any) -> tuple[list[dict[str, Any]], str]:
    """把判定下的内容摊平成 (条件列表, all|any)。

    三种写法都认：直接列表（默认 all）、{all: [...]}、{any: [...]}。
    认不出来就当空条件——空条件不命中，等于这条判定没写。
    """
    if isinstance(group, list):
        return [c for c in group if isinstance(c, dict)], "all"
    if isinstance(group, dict):
        for mode in ("all", "any"):
            items = group.get(mode)
            if isinstance(items, list):
                return [c for c in items if isinstance(c, dict)], mode
    return [], "all"


def group_holds(group: Any, values: dict[str, Any]) -> bool:
    items, mode = _conditions(group)
    if not items:
        return False
    results = []
    for cond in items:
        if "field" not in cond:
            results.append(False)
            continue
        left = resolve(values, str(cond["field"]))
        results.append(compare(str(cond.get("op") or "eq"), left, cond.get("value")))
    return all(results) if mode == "all" else any(results)


def verdict_for(rules: dict[str, Any], values: dict[str, Any]) -> tuple[str, str]:
    """返回 (verdict, 命中的规则描述)。都不命中就是 pass。"""
    for name in ORDER:
        group = (rules or {}).get(name)
        if group is None:
            continue
        if group_holds(group, values):
            return name, f"{name}: {_describe(group)}"
    return "pass", ""


def _describe(group: Any) -> str:
    items, mode = _conditions(group)
    joiner = " 且 " if mode == "all" else " 或 "
    return joiner.join(
        f"{c.get('field')} {c.get('op')} {c.get('value')}" for c in items
    )
