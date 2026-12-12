"""派单闸门。规则写在 07-assets/policies/gates.yaml，这里只负责求值。

一条规则长这样：取什么指标（metric）、怎么比（op）、跟谁比（threshold /
threshold_ref）、命中后怎么办（verdict）、是否启用（enabled）。引擎按文件顺序
遍历，hard 与 breaker 第一条命中即返回，soft 只记预警继续往下判。

指标是有限枚举，都从 ledger 一次聚合算出来；阈值仍走 limits.yaml 的
defaults + scopes 分账，所以每个专家数值不同不用在规则里重复写。

改 gates.yaml 或 limits.yaml 都即时生效（按 mtime 缓存），不用重启。
"""
from __future__ import annotations

import hashlib
import json
import operator
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

import ledger
from config import REPO_ROOT

LIMITS_PATH = REPO_ROOT / "07-assets" / "policies" / "limits.yaml"
GATES_PATH = REPO_ROOT / "07-assets" / "policies" / "gates.yaml"

NUMERIC_KEYS = (
    "min_interval_s",
    "max_calls_per_minute",
    "max_calls_per_hour",
    "max_tokens_per_hour",
    "max_tokens_per_day",
    "max_tokens_per_month",
    "max_consecutive_errors",
    "cooldown_s",
    "max_repeat_fingerprint",
)

_TOKEN_WINDOWS = (
    ("hour", "max_tokens_per_hour", 3600),
    ("day", "max_tokens_per_day", 86400),
    ("month", "max_tokens_per_month", 30 * 86400),
)

WINDOW_SECONDS = (("minute", 60), ("hour", 3600), ("day", 86400), ("month", 30 * 86400))

# 规则里的 window 键 -> (usage 里的窗口名, 秒数)。只认这四个。
WINDOWS = {
    "1m": ("minute", 60),
    "1h": ("hour", 3600),
    "1d": ("day", 86400),
    "30d": ("month", 30 * 86400),
}

METRICS = {
    "breaker_remaining": "熔断剩余秒数",
    "consecutive_errors": "连续失败次数",
    "elapsed_since_last": "距上次派单秒数",
    "calls": "窗口内调用次数",
    "tokens": "窗口内 token 合计",
    "fingerprint_hits": "同指纹在窗口内出现次数",
    "budget_ratio": "最紧的 token 窗口占用比",
}

OPS = {
    "gt": (operator.gt, ">"),
    "gte": (operator.ge, ">="),
    "lt": (operator.lt, "<"),
    "lte": (operator.le, "<="),
    "eq": (operator.eq, "="),
}

VERDICTS = ("soft", "hard", "breaker")
RETRIES = ("remaining", "cooldown", "gap", "window", "none")

WHY = {
    "GATE_BREAKER": "该专家处于熔断冷却期",
    "GATE_MIN_INTERVAL": "距上次派单太近",
    "GATE_CALL_RATE": "本窗口内调用次数已到上限",
    "GATE_TOKEN_BUDGET": "本窗口内 token 已到上限",
    "GATE_REPEAT": "同一个问题重复派单次数过多",
}

_cache: dict[str, Any] = {"stamp": None, "spec": {}}
_gates_cache: dict[str, Any] = {"stamp": None, "spec": {}}


def _read_yaml(path: Path, cache: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return {}
    stamp = path.stat().st_mtime_ns
    if cache["stamp"] != stamp:
        cache["spec"] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        cache["stamp"] = stamp
    return cache["spec"]


def load_limits() -> dict[str, Any]:
    """按 mtime 缓存，改文件即时生效，不用重启服务。"""
    if not LIMITS_PATH.exists():
        return {"defaults": {}, "scopes": []}
    return _read_yaml(LIMITS_PATH, _cache)


def load_gates() -> dict[str, Any]:
    """规则表。文件不在就退化成空表。"""
    if not GATES_PATH.exists():
        return {"enabled": False, "rules": []}
    spec = _read_yaml(GATES_PATH, _gates_cache)
    spec.setdefault("enabled", True)
    spec.setdefault("rules", [])
    return spec


def rules(enabled_only: bool = False) -> list[dict[str, Any]]:
    spec = load_gates()
    if not spec.get("enabled", True):
        return []
    items = list(spec.get("rules") or [])
    if enabled_only:
        return [r for r in items if r.get("enabled", True)]
    return items


def gate_enabled() -> bool:
    return bool(load_gates().get("enabled", True))


# ---------- 阈值：defaults 打底，命中的 scope 收窄 ----------


def _scope_hits(scope: dict[str, Any], expert: str, project: str, requester: str) -> bool:
    match = scope.get("match") or {}
    if not match:
        return False
    actual = {"expert": expert, "project": project, "requester": requester}
    for key, want in match.items():
        if key not in actual or actual[key] != want:
            return False
    return True


def effective_limits_from(
    spec: dict[str, Any], expert: str, project: str = "", requester: str = ""
) -> dict[str, Any]:
    """默认值打底，命中的 scope 逐条收窄；数值字段取非 0 的最小值。

    单独抽出来是为了让模拟能拿一份草案 spec 直接算，不碰模块缓存。
    """
    out: dict[str, Any] = {key: 0 for key in NUMERIC_KEYS}
    out["soft_ratio"] = 0.8
    for key, value in (spec.get("defaults") or {}).items():
        out[key] = value
    for scope in spec.get("scopes") or []:
        if not _scope_hits(scope, expert, project, requester):
            continue
        for key, value in (scope.get("limits") or {}).items():
            if key in NUMERIC_KEYS and isinstance(value, (int, float)):
                if value <= 0:
                    continue
                current = out.get(key) or 0
                out[key] = float(value) if current <= 0 else min(float(current), float(value))
            else:
                out[key] = value
    for key in NUMERIC_KEYS:
        if isinstance(out.get(key), float) and float(out[key]).is_integer():
            out[key] = int(out[key])
    return out


def effective_limits(expert: str, project: str = "", requester: str = "") -> dict[str, Any]:
    return effective_limits_from(load_limits(), expert, project, requester)


def resolve_threshold(rule: dict[str, Any], limits: dict[str, Any]) -> float | None:
    """threshold 是字面量；threshold_ref 去 limits 里取。引用为 0 表示不限，返回 None。"""
    if "threshold" in rule:
        return float(rule["threshold"])
    ref = str(rule.get("threshold_ref") or "")
    if not ref:
        return None
    try:
        value = float(limits.get(ref, 0) or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def fingerprint(expert: str, question: str, context: dict[str, Any]) -> str:
    """同专家 + 同问题 + 同快照 = 同一次活。只看问题不看快照会把正常复核也拦掉。"""
    raw = json.dumps(
        {"expert": expert, "question": question, "context": context},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _parse(stamp: str) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def _next_boundary(window: str, now: datetime) -> int:
    """窗口还剩多少秒重置，用于告诉调用方什么时候可以再试。"""
    kind = WINDOWS.get(window, ("hour", 3600))[0]
    if kind == "minute":
        return int(60 - now.second)
    if kind == "hour":
        return int(3600 - now.minute * 60 - now.second)
    if kind == "day":
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return int((tomorrow - now).total_seconds())
    first = (now.replace(day=1) + timedelta(days=32)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    return int((first - now).total_seconds())


# ---------- 指标求值 ----------


def _windows(now: datetime, expert: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for name, seconds in WINDOW_SECONDS:
        out[name] = ledger.usage_since(
            (now - timedelta(seconds=seconds)).isoformat(), expert=expert
        )
    return out


def budget_ratio(usage: dict[str, dict[str, int]], limits: dict[str, Any]) -> float:
    """三个 token 窗口里最紧的那个占比。没有任何上限时为 0。"""
    best = 0.0
    for name, key, _ in _TOKEN_WINDOWS:
        limit = int(limits.get(key) or 0)
        if limit > 0:
            best = max(best, usage.get(name, {}).get("tokens", 0) / limit)
    return best


def remaining_tokens(decision: dict[str, Any]) -> int:
    """决策里最紧的 token 窗口还剩多少。0 表示三个窗口都不设限。"""
    usage = decision.get("usage") or {}
    limits = decision.get("limits") or {}
    caps: list[int] = []
    for name, key, _ in _TOKEN_WINDOWS:
        limit = int(limits.get(key) or 0)
        if limit <= 0:
            continue
        used = int((usage.get(name) or {}).get("tokens", 0))
        caps.append(max(0, limit - used))
    return min(caps) if caps else 0


def _context(expert: str, ts: datetime, fp: str) -> dict[str, Any]:
    usage = _windows(ts, expert)
    last = _parse(ledger.last_at(expert))
    return {
        "usage": usage,
        "last_at": last,
        "last_seconds": (ts - last).total_seconds() if last else None,
        "breaker_at": _parse(ledger.last_breaker_at(expert)),
        "consecutive_errors": ledger.consecutive_errors(expert),
        "fingerprint_hits": (
            ledger.count_fingerprint(fp, (ts - timedelta(hours=1)).isoformat()) if fp else 0
        ),
    }


def metric_value(rule: dict[str, Any], ctx: dict[str, Any], limits: dict[str, Any]) -> float:
    """一条规则此刻的指标值。不认识的 metric 当 0，等价于不命中。"""
    metric = str(rule.get("metric") or "")
    name = WINDOWS.get(str(rule.get("window") or ""), ("", 0))[0]
    usage = ctx["usage"]
    if metric == "breaker_remaining":
        return float(ctx.get("breaker_remaining") or 0)
    if metric == "consecutive_errors":
        return float(ctx.get("consecutive_errors") or 0)
    if metric == "elapsed_since_last":
        gap = ctx.get("last_seconds")
        return float(gap) if gap is not None else 1e9
    if metric == "calls":
        return float(usage.get(name, {}).get("calls", 0))
    if metric == "tokens":
        return float(usage.get(name, {}).get("tokens", 0))
    if metric == "fingerprint_hits":
        return float(ctx.get("fingerprint_hits") or 0)
    if metric == "budget_ratio":
        return float(budget_ratio(usage, limits))
    return 0.0


def _retry(rule: dict[str, Any], value: float, threshold: float, limits: dict[str, Any], ts: datetime) -> int:
    mode = str(rule.get("retry") or "none")
    if mode == "remaining":
        return int(value)
    if mode == "cooldown":
        return int(limits.get("cooldown_s") or 0)
    if mode == "gap":
        return max(1, int(threshold - value) + 1)
    if mode == "window":
        return _next_boundary(str(rule.get("window") or "1h"), ts)
    return 0


def _hit(rule: dict[str, Any], value: float, threshold: float) -> bool:
    op_fn = OPS.get(str(rule.get("op") or "gte"), (operator.ge, ">="))[0]
    try:
        return bool(op_fn(value, threshold))
    except TypeError:
        return False


def display_expr(rule: dict[str, Any], threshold: float | None) -> str:
    """给人看的判定式，例如 calls_1m >= 60。"""
    metric = str(rule.get("metric") or "")
    window = str(rule.get("window") or "")
    left = f"{metric}_{window}" if window else metric
    op_text = OPS.get(str(rule.get("op") or "gte"), (operator.ge, ">="))[1]
    return f"{left} {op_text} {'—' if threshold is None else fmt_num(threshold)}"


def fmt_num(value: float | int | None) -> str:
    if value is None:
        return "—"
    number = float(value)
    if number >= 1_000_000:
        return f"{number / 1_000_000:.2f}M"
    if number >= 10_000:
        return f"{number / 1000:.0f}k"
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


# ---------- 判定 ----------


def check(
    expert: str,
    project: str = "",
    requester: str = "",
    question: str = "",
    context: dict[str, Any] | None = None,
    now: datetime | None = None,
    record: bool = True,
) -> dict[str, Any]:
    """按规则表逐条判。allow=False 时调用方不能发请求。"""
    ts = now or datetime.now(timezone.utc)
    project = project or requester
    limits = effective_limits(expert, project, requester)
    fp = fingerprint(expert, question, context or {})
    ctx = _context(expert, ts, fp)
    ctx["breaker_remaining"] = ledger.breaker_remaining(
        expert, int(limits.get("cooldown_s") or 0), ts
    )
    usage = ctx["usage"]

    soft_rule: dict[str, Any] | None = None
    soft_value = 0.0
    soft_threshold = 0.0

    def decision(
        allow: bool,
        verdict: str,
        code: str,
        message: str,
        retry: int,
        rule: dict[str, Any] | None = None,
        value: float = 0.0,
        threshold: float = 0.0,
    ) -> dict[str, Any]:
        rule = rule or {}
        detail = {
            "expert": expert,
            "code": code,
            "rule_id": rule.get("id", ""),
            "metric": rule.get("metric", ""),
            "op": rule.get("op", ""),
            "value": value,
            "threshold": threshold,
            "why": rule.get("desc") or WHY.get(code, ""),
            "retry_after_s": retry,
            "limits": limits,
            "usage": usage,
        }
        return {
            "allow": allow,
            "verdict": verdict,
            "code": code,
            "rule_id": rule.get("id", ""),
            "value": value,
            "threshold": threshold,
            "message": message,
            "retry_after_s": retry,
            "limits": limits,
            "usage": usage,
            "fingerprint": fp,
            "soft_window": str((soft_rule or {}).get("id") or ""),
            "detail": detail,
        }

    for rule in rules(enabled_only=True):
        threshold = resolve_threshold(rule, limits)
        if threshold is None:
            continue
        # 同一次故障只熔断一次：熔断之后还没有新的 execution，就不重复计。
        if rule.get("rearm") and ctx.get("breaker_at") and ctx.get("last_at"):
            if ctx["last_at"] <= ctx["breaker_at"]:
                continue

        value = metric_value(rule, ctx, limits)
        if not _hit(rule, value, threshold):
            continue

        verdict = str(rule.get("verdict") or "hard")
        if verdict == "soft":
            if soft_rule is None:
                soft_rule, soft_value, soft_threshold = rule, value, threshold
            continue

        retry = _retry(rule, value, threshold, limits, ts)
        code = str(rule.get("code") or "GATE_" + str(rule.get("id") or "").upper())
        desc = str(rule.get("desc") or WHY.get(code, ""))
        message = f"{desc}（{display_expr(rule, threshold)}，当前 {fmt_num(value)}）"
        if record and verdict == "breaker" and rule.get("metric") == "consecutive_errors":
            ledger.record_gate_event(
                run_id=f"gate-{expert}-{int(ts.timestamp())}",
                expert=expert,
                verdict="breaker",
                code=code,
                detail={
                    "rule_id": rule.get("id", ""),
                    "consecutive_errors": value,
                    "max_consecutive_errors": threshold,
                    "cooldown_s": int(limits.get("cooldown_s") or 0),
                },
                at=ts.isoformat(),
                requester=requester,
                project=project,
            )
        return decision(
            False,
            "breaker" if verdict == "breaker" else "hard",
            code,
            message,
            retry,
            rule,
            value,
            threshold,
        )

    if soft_rule is not None:
        soft_id = str(soft_rule.get("id") or "")
        message = f"命中预警规则 {soft_id}（当前 {fmt_num(soft_value)}，阈值 {fmt_num(soft_threshold)}），照常放行"
        code = str(soft_rule.get("code") or "GATE_SOFT_TOKEN")
        out = decision(True, "soft", code, message, 0, soft_rule, soft_value, soft_threshold)
        out["detail"]["why"] = str(soft_rule.get("desc") or message)
        return out

    return decision(True, "ok", "", "", 0)


# ---------- 页面视图 ----------


def rule_view(
    expert: str, project: str = "", requester: str = "", now: datetime | None = None
) -> list[dict[str, Any]]:
    """规则表：每条规则此刻的生效阈值、当前值、状态。给页面渲染，只读。"""
    ts = now or datetime.now(timezone.utc)
    project = project or requester
    limits = effective_limits(expert, project, requester)
    ctx = _context(expert, ts, "")
    ctx["breaker_remaining"] = ledger.breaker_remaining(
        expert, int(limits.get("cooldown_s") or 0), ts
    )

    out: list[dict[str, Any]] = []
    global_on = gate_enabled()
    for rule in rules(enabled_only=False):
        threshold = resolve_threshold(rule, limits)
        value = metric_value(rule, ctx, limits) if threshold is not None else 0.0
        enabled = bool(rule.get("enabled", True)) and global_on
        if not enabled:
            state = "off"
        elif threshold is None:
            state = "open"
        elif _hit(rule, value, threshold):
            state = "soft" if str(rule.get("verdict")) == "soft" else "hit"
        else:
            state = "ok"
        ratio = min(1.0, value / threshold) if threshold else 0.0
        out.append(
            {
                "id": str(rule.get("id") or ""),
                "code": str(rule.get("code") or ""),
                "desc": str(rule.get("desc") or ""),
                "metric": str(rule.get("metric") or ""),
                "window": str(rule.get("window") or ""),
                "op": str(rule.get("op") or "gte"),
                "op_text": OPS.get(str(rule.get("op") or "gte"), (operator.ge, ">="))[1],
                "verdict": str(rule.get("verdict") or "hard"),
                "enabled": bool(rule.get("enabled", True)),
                "threshold": threshold,
                "threshold_ref": str(rule.get("threshold_ref") or ""),
                "expr": display_expr(rule, threshold),
                "value": round(value, 2),
                "called": fmt_num(value),
                "threshold_text": fmt_num(threshold) if threshold is not None else "不限",
                "ratio": round(ratio, 4),
                "state": state,
            }
        )
    return out


# ---------- 草案模拟 ----------


def simulate(
    draft_rules: list[dict[str, Any]] | None = None,
    draft_limits: dict[str, Any] | None = None,
    hours: int = 24,
    now: datetime | None = None,
) -> dict[str, Any]:
    """拿近 N 小时的真实执行重放一遍，告诉你草案会多拦几次、拦了谁。

    breaker 类规则不参与重放：它依赖「熔断之后又失败过没有」这种运行期状态，
    历史表里没有，硬算会给出不可信的数字。这类规则在返回里单独列出来。
    """
    ts = now or datetime.now(timezone.utc)
    since = (ts - timedelta(hours=hours)).isoformat()
    rows = ledger.history(since)

    live_limits = load_limits()
    target_limits = draft_limits if draft_limits is not None else live_limits
    live_rules = rules(enabled_only=True)
    target_rules = draft_rules if draft_rules is not None else live_rules

    playable = [r for r in target_rules if str(r.get("verdict")) != "breaker"]
    skipped = [str(r.get("id") or "") for r in target_rules if str(r.get("verdict")) == "breaker"]
    baseline = _replay(
        [r for r in live_rules if str(r.get("verdict")) != "breaker"], live_limits, rows, ts
    )
    draft = _replay(playable, target_limits, rows, ts)

    return {
        "window_hours": hours,
        "samples": len(rows),
        "skipped_rules": skipped,
        "baseline": baseline,
        "draft": draft,
        "delta_blocked": draft["blocked"] - baseline["blocked"],
        "delta_soft": draft["soft"] - baseline["soft"],
    }


def _replay(
    rules_in: list[dict[str, Any]],
    limits_spec: dict[str, Any],
    rows: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    """按时间升序逐条判：判的时候只看到这条之前的记录，判完再把自己放进去。"""
    ring: dict[str, list[dict[str, Any]]] = defaultdict(list)
    blocked = 0
    soft = 0
    by_rule: Counter[str] = Counter()
    by_expert: Counter[str] = Counter()
    hits: list[dict[str, Any]] = []

    for row in rows:
        expert = str(row.get("expert") or "")
        project = str(row.get("project") or row.get("requester") or "")
        requester = str(row.get("requester") or "")
        at = _parse(str(row.get("created_at") or "")) or now
        items = ring[expert]
        limits = effective_limits_from(limits_spec, expert, project, requester)

        usage = {
            name: {
                "calls": sum(1 for it in items if it["at"] >= at - timedelta(seconds=seconds)),
                "tokens": sum(
                    it["tokens"] for it in items if it["at"] >= at - timedelta(seconds=seconds)
                ),
            }
            for name, seconds in WINDOW_SECONDS
        }
        last = items[-1]["at"] if items else None
        ctx = {
            "usage": usage,
            "last_seconds": (at - last).total_seconds() if last else None,
            "consecutive_errors": 0,
            "breaker_at": None,
            "last_at": last,
            "fingerprint_hits": sum(
                1
                for it in items
                if it["fp"] == row.get("fingerprint") and it["at"] >= at - timedelta(hours=1)
            ),
        }

        for rule in rules_in:
            threshold = resolve_threshold(rule, limits)
            if threshold is None:
                continue
            value = metric_value(rule, ctx, limits)
            if not _hit(rule, value, threshold):
                continue
            rule_id = str(rule.get("id") or "")
            by_rule[rule_id] += 1
            if str(rule.get("verdict")) == "soft":
                soft += 1
                continue
            blocked += 1
            by_expert[expert] += 1
            if len(hits) < 20:
                hits.append(
                    {
                        "at": str(row.get("created_at") or "")[:16].replace("T", " "),
                        "expert": expert,
                        "rule_id": rule_id,
                        "value": round(value, 2),
                        "threshold": round(threshold, 2),
                    }
                )
            break

        ring[expert].append(
            {"at": at, "tokens": int(row.get("tokens") or 0), "fp": row.get("fingerprint")}
        )

    return {
        "blocked": blocked,
        "soft": soft,
        "by_rule": dict(by_rule),
        "by_expert": dict(by_expert),
        "hits": hits,
    }


# ---------- 校验与回写 ----------


def validate_rules(items: list[dict[str, Any]]) -> dict[str, Any]:
    """提交前校验草案。只认枚举内的值，不认表达式。"""
    errors: list[str] = []
    seen: set[str] = set()
    for index, rule in enumerate(items, start=1):
        rid = str(rule.get("id") or "").strip()
        if not rid:
            errors.append(f"第 {index} 条缺少 id")
            continue
        if rid in seen:
            errors.append(f"id 重复：{rid}")
        seen.add(rid)
        if str(rule.get("metric") or "") not in METRICS:
            errors.append(f"{rid}: metric 只能是 {', '.join(METRICS)}")
        if str(rule.get("op") or "") not in OPS:
            errors.append(f"{rid}: op 只能是 {', '.join(OPS)}")
        if str(rule.get("verdict") or "") not in VERDICTS:
            errors.append(f"{rid}: verdict 只能是 {', '.join(VERDICTS)}")
        if str(rule.get("retry") or "none") not in RETRIES:
            errors.append(f"{rid}: retry 只能是 {', '.join(RETRIES)}")
        window = str(rule.get("window") or "")
        if window and window not in WINDOWS:
            errors.append(f"{rid}: window 只能是 {', '.join(WINDOWS)}")
        if "threshold" not in rule and not rule.get("threshold_ref"):
            errors.append(f"{rid}: threshold 或 threshold_ref 必须有一个")
    return {"ok": not errors, "errors": errors, "count": len(items)}


def render_rules_yaml(items: list[dict[str, Any]]) -> str:
    """把草案写回 yaml 文本。固定键顺序，方便人看 diff。"""
    order = (
        "id",
        "code",
        "desc",
        "metric",
        "window",
        "op",
        "threshold",
        "threshold_ref",
        "verdict",
        "retry",
        "rearm",
        "enabled",
    )
    cleaned: list[dict[str, Any]] = []
    for rule in items:
        cleaned.append({key: rule[key] for key in order if key in rule})
    spec = {
        "version": 2,
        "enabled": bool(load_gates().get("enabled", True)),
        "windows": {key: value[1] for key, value in WINDOWS.items()},
        "rules": cleaned,
    }
    header = (
        "# 闸门规则。判定住本文件，数值住 limits.yaml，改完即时生效（按 mtime 缓存）。\n"
        "# metric 与 op 是有限枚举，不能写表达式；要加新指标得改 gate.py 的取数函数。\n"
        "# 命中按文件顺序，hard/breaker 第一条命中即返回；soft 只记预警，继续往下判。\n"
        "# threshold 是字面量；threshold_ref 指向 limits.yaml 的字段名，那里为 0 表示不限。\n\n"
    )
    return header + yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=200)


LIMIT_KEYS = NUMERIC_KEYS + ("soft_ratio",)


def clean_limits(spec: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """把页面交上来的阈值草案规范化：只留认识的字段，负数与未知键都报出来。"""
    errors: list[str] = []
    defaults: dict[str, Any] = {}
    for key, value in (spec.get("defaults") or {}).items():
        if key not in LIMIT_KEYS:
            errors.append(f"defaults 里有未知字段 {key}")
            continue
        if key == "soft_ratio":
            try:
                number = float(value)
            except (TypeError, ValueError):
                errors.append("soft_ratio 必须是数字")
                continue
            if not 0 < number <= 1:
                errors.append("soft_ratio 必须在 0 到 1 之间")
                continue
            defaults[key] = round(number, 2)
            continue
        try:
            number = int(value or 0)
        except (TypeError, ValueError):
            errors.append(f"{key} 必须是整数")
            continue
        if number < 0:
            errors.append(f"{key} 不能为负")
            continue
        defaults[key] = number

    scopes: list[dict[str, Any]] = []
    for index, scope in enumerate(spec.get("scopes") or [], start=1):
        match = scope.get("match") or {}
        if not match or not set(match).issubset({"expert", "project", "requester"}):
            errors.append(f"第 {index} 个 scope 的 match 只能用 expert / project / requester")
            continue
        limits: dict[str, int] = {}
        for key, value in (scope.get("limits") or {}).items():
            if key not in NUMERIC_KEYS:
                errors.append(f"第 {index} 个 scope 有未知字段 {key}")
                continue
            limits[key] = int(value or 0)
        scopes.append({"match": match, "limits": limits})
    return {"defaults": defaults, "scopes": scopes}, errors


def render_limits_yaml(spec: dict[str, Any]) -> str:
    header = (
        "version: 1\n"
        "# 闸门阈值。写在定义层（本仓），运行用量记在仓外 execution.sqlite3。\n"
        "# 数值 0 = 不限。多个 scope 命中时取最严（非 0 取最小值），defaults 打底。\n"
        "# soft_ratio：token 用到硬上限的这个比例时记一条预警，不拦。\n\n"
    )
    body = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=200)
    return header + body


def snapshot(
    expert: str, project: str = "", requester: str = "", now: datetime | None = None
) -> dict[str, Any]:
    """只读快照，给页面渲染用量条和状态灯。"""
    ts = now or datetime.now(timezone.utc)
    limits = effective_limits(expert, project or requester, requester)
    usage = _windows(ts, expert)
    remain = ledger.breaker_remaining(expert, int(limits.get("cooldown_s") or 0), ts)
    ratio = float(limits.get("soft_ratio") or 0.8)
    views = rule_view(expert, project, requester, ts)
    warm = any(v["state"] == "soft" for v in views)
    state = "breaker" if remain > 0 else ("soft" if warm else "ok")
    return {
        "expert": expert,
        "state": state,
        "cooldown_remaining_s": remain,
        "limits": limits,
        "usage": usage,
        "consecutive_errors": ledger.consecutive_errors(expert),
        "rules": views,
        "gate_enabled": gate_enabled(),
        "soft_ratio": ratio,
    }
