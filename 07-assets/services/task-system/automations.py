"""SOP 自动化（第一版）：按 cron 定时新建流程，不自动派单、不自动推进。

规则保存在数据卷 taskdb.sqlite3 的 sop_automations 表；每次触发在 automation_runs
留一条记录，并创建一条普通流程。流程后续仍按流程台由人派发、查看结论和推进。
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import flows
import triggers

try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo(os.getenv("AUTOMATION_TZ", "Asia/Shanghai"))
except Exception:  # 容器缺少 tzdata 时退回固定东八区
    TZ = timezone(timedelta(hours=8), "Asia/Shanghai")

CRON_HINT = "cron 需要 5 段：分 时 日 月 周（例如 0 8 * * 1-5 表示工作日 8:00）"


class AutomationError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def data_dir() -> Path:
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (flows.REPO_ROOT.parent / "aiemployee-data").resolve()


def db_path() -> Path:
    return data_dir() / "taskdb.sqlite3"


def template_path() -> Path:
    """默认 context 模板保存在数据卷，属于运行时数据，不写进代码仓库。"""
    return data_dir() / "context_templates.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sop_automations (
                id TEXT PRIMARY KEY,
                project TEXT NOT NULL,
                name TEXT NOT NULL,
                sop_id TEXT NOT NULL,
                cron TEXT NOT NULL,
                context_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                operator TEXT NOT NULL,
                last_run_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                automation_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                status TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_automation_runs ON automation_runs(automation_id, at)"
        )


def _validate_cron_parts(expr: str) -> None:
    parts = str(expr or "").strip().split()
    if len(parts) != 5:
        raise AutomationError("CRON_INVALID", CRON_HINT)
    bounds = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]
    for part, (lo, hi) in zip(parts, bounds):
        for token in part.split(","):
            token = token.strip()
            if token == "*":
                continue
            if token.startswith("*/"):
                step = token[2:]
                if not step.isdigit() or int(step) <= 0:
                    raise AutomationError("CRON_INVALID", f"cron 步长不合法：{token}；{CRON_HINT}")
                continue
            if "-" in token:
                pair = token.split("-", 1)
                if not all(x.isdigit() for x in pair):
                    raise AutomationError("CRON_INVALID", f"cron 范围不合法：{token}；{CRON_HINT}")
                a, b = int(pair[0]), int(pair[1])
                if not (lo <= a <= b <= hi):
                    raise AutomationError("CRON_INVALID", f"cron 数值超出范围：{token}（允许 {lo}-{hi}）")
                continue
            if token.isdigit() and lo <= int(token) <= hi:
                continue
            raise AutomationError("CRON_INVALID", f"cron 字段不合法：{token}（允许 {lo}-{hi}）；{CRON_HINT}")


def _validate_sop(project: str, sop_id: str) -> None:
    spec = flows.parse_sop(sop_id)
    if spec is None:
        raise AutomationError("SOP_NOT_FOUND", f"SOP 不存在：{sop_id}")
    target = next((s for s in flows.list_sops() if str(s.get("id")) == sop_id), None)
    if target is None:
        raise AutomationError("SOP_NOT_FOUND", f"SOP 未在注册表登记：{sop_id}")
    used_by = [str(x) for x in (target.get("used_by") or [])]
    if used_by and project not in used_by:
        raise AutomationError("SOP_NOT_IN_PROJECT", f"SOP「{target.get('name') or sop_id}」不属于项目 {project}")


def _clean_context(context: Any) -> dict[str, Any]:
    if context is None:
        return {}
    if not isinstance(context, dict):
        raise AutomationError("CONTEXT_INVALID", "context 必须是 JSON 对象")
    try:
        text = json.dumps(context, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise AutomationError("CONTEXT_INVALID", "context 无法序列化为 JSON") from exc
    if len(text) > 200_000:
        raise AutomationError("CONTEXT_TOO_LARGE", "context 过大，请控制在 200KB 以内")
    return context


def _public(row: sqlite3.Row | dict[str, Any], lasts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    data = dict(row)
    data["enabled"] = bool(data.get("enabled"))
    try:
        data["context"] = json.loads(data.pop("context_json", "{}") or "{}")
    except ValueError:
        data["context"] = {}
    data["last_run"] = lasts.get(str(data.get("id") or ""))
    return data


def _last_runs(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        """SELECT automation_id, run_id, status, detail_json, at
             FROM automation_runs
            WHERE id IN (SELECT MAX(id) FROM automation_runs GROUP BY automation_id)"""
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = dict(row)
        try:
            detail = json.loads(item.pop("detail_json", "{}") or "{}")
        except ValueError:
            detail = {}
        item["detail"] = detail
        out[str(item["automation_id"])] = item
    return out


def get_context_template(project: str, sop_id: str) -> dict[str, Any]:
    """按项目 + SOP 取默认 context 模板；没有模板或文件损坏时返回空 context。"""
    project = str(project or "").strip()
    sop_id = str(sop_id or "").strip()
    empty = {"project": project, "sop_id": sop_id, "name": "", "context": {}}
    path = template_path()
    if not project or not sop_id or not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    entries: list[dict[str, Any]] = []
    if isinstance(data, dict):
        if isinstance(data.get("templates"), list):
            entries = [x for x in data["templates"] if isinstance(x, dict)]
        else:
            for key, ctx in data.items():
                if isinstance(ctx, dict) and key == f"{project}/{sop_id}":
                    return {"project": project, "sop_id": sop_id, "name": "", "context": ctx}
    for entry in entries:
        if str(entry.get("project") or "") == project and str(entry.get("sop_id") or "") == sop_id:
            ctx = entry.get("context")
            if not isinstance(ctx, dict):
                ctx = {}
            return {
                "project": project,
                "sop_id": sop_id,
                "name": str(entry.get("name") or ""),
                "context": ctx,
            }
    return empty


def list_automations(project: str) -> list[dict[str, Any]]:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM sop_automations WHERE project=? ORDER BY created_at DESC", (project,)
        ).fetchall()
        lasts = _last_runs(conn)
    return [_public(row, lasts) for row in rows]


def get_automation(automation_id: str) -> dict[str, Any] | None:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM sop_automations WHERE id=?", (automation_id,)
        ).fetchone()
        if row is None:
            return None
        return _public(row, _last_runs(conn))


def _new_id(sop_id: str) -> str:
    base = str(sop_id).split("@")[0].lower()
    base = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in base).strip("-") or "sop"
    return f"auto-{base}-{uuid.uuid4().hex[:6]}"


def create_automation(
    project: str,
    name: str,
    sop_id: str,
    cron: str,
    context: dict[str, Any] | None = None,
    enabled: bool = True,
    operator: str = "Owner",
) -> dict[str, Any]:
    project = str(project or "").strip()
    name = str(name or "").strip()
    sop_id = str(sop_id or "").strip()
    cron = " ".join(str(cron or "").split())
    if not project:
        raise AutomationError("PROJECT_REQUIRED", "缺少项目编号")
    if not name:
        raise AutomationError("NAME_REQUIRED", "请填写自动化名称")
    if len(name) > 80:
        raise AutomationError("NAME_TOO_LONG", "自动化名称请控制在 80 字以内")
    _validate_sop(project, sop_id)
    _validate_cron_parts(cron)
    ctx = _clean_context(context)
    init_db()
    automation_id = _new_id(sop_id)
    now = _now()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute(
            """INSERT INTO sop_automations
               (id, project, name, sop_id, cron, context_json, enabled, operator, last_run_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)""",
            (
                automation_id,
                project,
                name,
                sop_id,
                cron,
                json.dumps(ctx, ensure_ascii=False),
                1 if enabled else 0,
                str(operator or "Owner"),
                now,
                now,
            ),
        )
    return get_automation(automation_id) or {"status": "FAIL"}


def update_automation(
    automation_id: str, patch: dict[str, Any], operator: str = "Owner"
) -> dict[str, Any]:
    current = get_automation(automation_id)
    if current is None:
        raise AutomationError("AUTOMATION_NOT_FOUND", "自动化任务不存在")
    project = str(current.get("project") or "")
    name = str(patch.get("name", current.get("name")) or "").strip()
    sop_id = str(patch.get("sop_id", current.get("sop_id")) or "").strip()
    cron = " ".join(str(patch.get("cron", current.get("cron")) or "").split())
    context = patch.get("context", current.get("context") or {})
    enabled = bool(patch.get("enabled", current.get("enabled")))
    if not name:
        raise AutomationError("NAME_REQUIRED", "请填写自动化名称")
    _validate_sop(project, sop_id)
    _validate_cron_parts(cron)
    ctx = _clean_context(context)
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute(
            """UPDATE sop_automations
                  SET name=?, sop_id=?, cron=?, context_json=?, enabled=?, operator=?, updated_at=?
                WHERE id=?""",
            (
                name[:80],
                sop_id,
                cron,
                json.dumps(ctx, ensure_ascii=False),
                1 if enabled else 0,
                str(operator or "Owner"),
                _now(),
                automation_id,
            ),
        )
    return get_automation(automation_id) or {"status": "FAIL"}


def set_enabled(automation_id: str, enabled: bool, operator: str = "Owner") -> dict[str, Any]:
    current = get_automation(automation_id)
    if current is None:
        raise AutomationError("AUTOMATION_NOT_FOUND", "自动化任务不存在")
    return update_automation(automation_id, {"enabled": bool(enabled)}, operator=operator)


def delete_automation(automation_id: str) -> bool:
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        cur = conn.execute("DELETE FROM sop_automations WHERE id=?", (automation_id,))
        return cur.rowcount > 0


def _record_run(automation_id: str, run_id: str, status: str, detail: dict[str, Any], at: str) -> None:
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute(
            "INSERT INTO automation_runs (automation_id, run_id, status, detail_json, at) VALUES (?, ?, ?, ?, ?)",
            (automation_id, run_id, status, json.dumps(detail, ensure_ascii=False), at),
        )


def _create_flow_for(row: dict[str, Any], ts: datetime) -> dict[str, Any]:
    automation_id = str(row["id"])
    context = json.loads(row.get("context_json") or "{}")
    operator = f"自动化·{row['name']}"
    base = f"{automation_id}-{ts.strftime('%Y%m%d%H%M%S')}"
    attempts = [base, f"{base}-{uuid.uuid4().hex[:4]}"]
    result: dict[str, Any] = {}
    run_id = base
    for candidate in attempts:
        run_id = candidate
        result = flows.create_flow(
            candidate,
            str(row["project"]),
            str(row["sop_id"]),
            context,
            operator,
            title=str(row["name"]),
        )
        if result.get("status") != "FAIL":
            break
        if result.get("code") != "RUN_ID_CONFLICT":
            break
    at = ts.astimezone(timezone.utc).isoformat()
    if result.get("status") == "FAIL":
        code = str(result.get("code") or "CREATE_FLOW_FAILED")
        message = str(result.get("message") or code)
        _record_run(automation_id, run_id, "failed", {"code": code, "message": message}, at)
        return {"automation_id": automation_id, "status": "failed", "code": code, "message": message, "run_id": run_id}
    _record_run(
        automation_id,
        run_id,
        "created",
        {"project": row["project"], "sop_id": row["sop_id"], "title": row["name"]},
        at,
    )
    return {"automation_id": automation_id, "status": "created", "run_id": run_id, "title": row["name"]}


def run_now(automation_id: str, now: datetime | None = None, operator: str = "Owner") -> dict[str, Any]:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM sop_automations WHERE id=?", (automation_id,)).fetchone()
    if row is None:
        raise AutomationError("AUTOMATION_NOT_FOUND", "自动化任务不存在")
    ts = (now or datetime.now(TZ)).astimezone(TZ)
    rule = dict(row)
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute(
            "UPDATE sop_automations SET last_run_at=?, updated_at=? WHERE id=?",
            (ts.astimezone(timezone.utc).isoformat(), _now(), automation_id),
        )
    return _create_flow_for(rule, ts)


def run_due(now: datetime | None = None) -> dict[str, Any]:
    """检查所有启用的自动化；同一规则同一分钟只触发一次。"""
    init_db()
    ts = (now or datetime.now(TZ)).astimezone(TZ)
    hour_key = ts.strftime("%Y%m%d%H%M")
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT * FROM sop_automations WHERE enabled=1 ORDER BY created_at").fetchall()
        due: list[dict[str, Any]] = []
        for row in rows:
            try:
                if not triggers.cron_matches(str(row["cron"] or ""), ts):
                    continue
            except Exception:
                continue
            last_at = str(row["last_run_at"] or "")
            if last_at:
                try:
                    last_dt = datetime.fromisoformat(last_at).astimezone(TZ)
                    if last_dt.strftime("%Y%m%d%H%M") == hour_key:
                        continue
                except ValueError:
                    pass
            conn.execute(
                "UPDATE sop_automations SET last_run_at=? WHERE id=?",
                (ts.astimezone(timezone.utc).isoformat(), row["id"]),
            )
            due.append(dict(row))
        conn.commit()
    created = [_create_flow_for(row, ts) for row in due]
    return {"status": "ok", "created": created}
