"""触发规则：满足条件就派单、提醒或生成待确认项。

规则写在 07-assets/policies/triggers.yaml，条件只支持结构化三段式
{field, op, value}，op 限 eq/neq/gt/gte/lt/lte/in/contains —— 不做表达式语言，
所以校验简单、没有注入面。总开关与单条 enabled 都为真才生效，默认全关。

cron 只实现五段（分 时 日 月 周），够表达"工作日收盘后"这类需求，
不引入调度框架。
"""
from __future__ import annotations

import inspect
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

SERVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVICE_DIR.parents[2]
TRIGGERS_PATH = REPO_ROOT / "07-assets" / "policies" / "triggers.yaml"

ALLOWED_OPS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "contains")


def data_dir() -> Path:
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (REPO_ROOT.parent / "aiemployee-data").resolve()


def db_path() -> Path:
    return data_dir() / "taskdb.sqlite3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trigger_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT NOT NULL,
                status TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_trigger_rule ON trigger_runs(rule_id, at)"
        )


def load_triggers() -> dict[str, Any]:
    if not TRIGGERS_PATH.exists():
        return {"triggers": {"enabled": False, "rules": []}}
    return yaml.safe_load(TRIGGERS_PATH.read_text(encoding="utf-8")) or {}


def _rules() -> list[dict[str, Any]]:
    return list((load_triggers().get("triggers") or {}).get("rules") or [])


def enabled() -> bool:
    return bool((load_triggers().get("triggers") or {}).get("enabled"))


# ---------- 条件 ----------


def resolve(ctx: dict[str, Any], path: str) -> Any:
    """按点取值，取不到给 None。"""
    cur: Any = ctx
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
        return left == right or (left is not None and str(left) == str(right))
    if op == "neq":
        return not compare("eq", left, right)
    if op in ("gt", "gte", "lt", "lte"):
        a, b = _num(left), _num(right)
        if a is None or b is None:
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "in":
        if isinstance(right, (list, tuple, set, str)):
            return left in right
        return False
    if op == "contains":
        if isinstance(left, (list, tuple, set, str)):
            return right in left
        return False
    return False


def conditions_hold(conditions: list[dict[str, Any]], ctx: dict[str, Any]) -> bool:
    """全部成立才算命中；没有条件等于恒成立。"""
    for cond in conditions or []:
        if not isinstance(cond, dict) or "field" not in cond:
            return False
        left = resolve(ctx, cond["field"])
        if not compare(str(cond.get("op", "eq")), left, cond.get("value")):
            return False
    return True


# ---------- cron ----------


def _field_match(spec: str, value: int, lo: int, hi: int) -> bool:
    for part in str(spec).split(","):
        part = part.strip()
        if part in ("", "*"):
            return True
        if part.startswith("*/"):
            try:
                step = int(part[2:])
            except ValueError:
                return False
            if step > 0 and (value - lo) % step == 0:
                return True
        elif "-" in part:
            try:
                a, b = part.split("-", 1)
                if int(a) <= value <= int(b):
                    return True
            except ValueError:
                return False
        elif part.isdigit() and int(part) == value:
            return True
    return False


def cron_matches(expr: str, moment: datetime) -> bool:
    """五段 cron（分 时 日 月 周）。日与周同时受限时按 cron 惯例取或。"""
    parts = str(expr).split()
    if len(parts) != 5:
        return False
    minute, hour, dom, month, dow = parts
    if not _field_match(minute, moment.minute, 0, 59):
        return False
    if not _field_match(hour, moment.hour, 0, 23):
        return False
    if not _field_match(month, moment.month, 1, 12):
        return False
    cron_dow = (moment.weekday() + 1) % 7
    dom_ok = dom in ("*", "") or _field_match(dom, moment.day, 1, 31)
    dow_ok = dow in ("*", "") or _field_match(dow, cron_dow, 0, 7)
    if dom in ("*", "") and dow in ("*", ""):
        return True
    if dom in ("*", ""):
        return dow_ok
    if dow in ("*", ""):
        return dom_ok
    return dom_ok or dow_ok


# ---------- 执行 ----------


def record_run(rule_id: str, status: str, detail: dict[str, Any]) -> None:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "INSERT INTO trigger_runs (rule_id, status, detail_json, at) VALUES (?, ?, ?, ?)",
            (rule_id, status, json.dumps(detail, ensure_ascii=False), _now()),
        )


def last_runs() -> dict[str, dict[str, Any]]:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT rule_id, status, detail_json, at FROM trigger_runs
               WHERE id IN (SELECT MAX(id) FROM trigger_runs GROUP BY rule_id)"""
        ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = dict(row)
        try:
            item["detail"] = json.loads(item.pop("detail_json"))
        except ValueError:
            item["detail"] = {}
        out[item["rule_id"]] = item
    return out


def ran_this_minute(rule_id: str) -> bool:
    """同一规则 60 秒内只跑一次，避免网关多实例或手动连点重复派单。

    按真实时间算，不按规则携带的虚拟时间 —— 留痕写的是真实时钟。
    """
    init_db()
    since = (datetime.now(timezone.utc) - timedelta(seconds=59)).isoformat()
    with sqlite3.connect(db_path()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM trigger_runs WHERE rule_id = ? AND at >= ?",
            (rule_id, since),
        ).fetchone()
    return int(row[0] or 0) > 0


def list_triggers() -> dict[str, Any]:
    """给页面：总开关、每条规则、上一次结果。"""
    lasts = last_runs()
    rules = []
    for rule in _rules():
        item = dict(rule)
        item["last"] = lasts.get(str(rule.get("id", "")))
        rules.append(item)
    return {"enabled": enabled(), "rules": rules}


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def run_due(
    now: datetime | None = None,
    dispatch: Callable[[dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """跑所有到期的定时规则。总开关关着就只回报，不动任何东西。"""
    ts = now or datetime.now(timezone.utc)
    if not enabled():
        return {"status": "skipped", "reason": "TRIGGERS_DISABLED", "ran": []}
    ran: list[dict[str, Any]] = []
    for rule in _rules():
        if not rule.get("enabled"):
            continue
        if rule.get("kind") != "schedule":
            continue
        if not cron_matches(str(rule.get("cron", "")), ts):
            continue
        rule_id = str(rule.get("id", ""))
        if ran_this_minute(rule_id):
            continue
        outcome = await _act(rule, {"now": ts.isoformat(), "scope": "schedule"}, ts, dispatch)
        ran.append({"id": rule_id, "action": rule.get("action"), **outcome})
    return {"status": "ok", "ran": ran}


async def run_event(
    event: str,
    ctx: dict[str, Any],
    dispatch: Callable[[dict[str, Any]], Any] | None = None,
) -> list[dict[str, Any]]:
    """事件触发：把事件名和快照丢进来，命中条件的规则各执行一次。"""
    if not enabled():
        return []
    out: list[dict[str, Any]] = []
    payload = {"event": event, **ctx}
    for rule in _rules():
        if not rule.get("enabled") or rule.get("kind") != "event":
            continue
        if str(rule.get("event", "")) != event:
            continue
        if not conditions_hold(rule.get("conditions") or [], payload):
            continue
        ts = datetime.now(timezone.utc)
        outcome = await _act(rule, payload, ts, dispatch)
        out.append({"id": rule.get("id"), "action": rule.get("action"), **outcome})
    return out


async def _act(
    rule: dict[str, Any],
    ctx: dict[str, Any],
    ts: datetime,
    dispatch: Callable[[dict[str, Any]], Any] | None,
) -> dict[str, Any]:
    """三种动作：notify 只记、confirm 等人、dispatch 直接调模型。"""
    rule_id = str(rule.get("id", ""))
    action = str(rule.get("action", "notify"))
    base = {"rule": rule_id, "action": action, "context": ctx}
    if action == "notify":
        record_run(rule_id, "notified", base)
        return {"status": "notified"}
    if action == "confirm":
        record_run(rule_id, "pending_confirm", base)
        return {"status": "pending_confirm"}
    if action == "dispatch":
        if dispatch is None:
            record_run(rule_id, "failed", {**base, "code": "DISPATCH_NOT_AVAILABLE"})
            return {"status": "failed", "code": "DISPATCH_NOT_AVAILABLE"}
        run_id = f"trg-{rule_id}-{ts.strftime('%Y%m%d%H%M')}"
        payload = {
            "run_id": run_id,
            "expert": str(rule.get("expert", "")),
            "question": str(rule.get("question", "")),
            "context": {"trigger": rule_id, **ctx},
        }
        try:
            status, body = await _maybe_await(dispatch(payload))
        except Exception as exc:  # 网络与下游错误都要留痕，不能静默
            record_run(rule_id, "failed", {**base, "code": "DISPATCH_ERROR", "message": str(exc)})
            return {"status": "failed", "code": "DISPATCH_ERROR", "message": str(exc)}
        ok = status == 200 and isinstance(body, dict) and body.get("status") == "ok"
        record_run(
            rule_id,
            "dispatched" if ok else "failed",
            {**base, "run_id": run_id, "http_status": status, "code": "" if ok else str(body.get("detail") or body)[:200]},
        )
        return {"status": "dispatched" if ok else "failed", "run_id": run_id, "http_status": status}
    record_run(rule_id, "failed", {**base, "code": "ACTION_UNKNOWN"})
    return {"status": "failed", "code": "ACTION_UNKNOWN"}
