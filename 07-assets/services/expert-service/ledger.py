"""execution 记录、token 账本与闸门事件。

幂等键是「调用方 + run_id」：同一个 run_id 在不同项目下互不相干，两个项目
各用各的业务单号不会互相顶掉。旧库仍以 run_id 单列为主键，init_db 里就地重建。
usage 落成两列整数是为了让窗口聚合走一条 SQL；旧库没有这几列，init_db 里按需补。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from config import data_dir

DB_NAME = "execution.sqlite3"

# 旧库升级用。列名 -> 类型，缺哪列补哪列，不重建表。
_MIGRATIONS = {
    "requester": "TEXT",
    "project": "TEXT",
    "fingerprint": "TEXT",
    "input_tokens": "INTEGER",
    "output_tokens": "INTEGER",
    # 岗位记账：哪个位子、在哪个环节被调用，用来按岗位聚合和倒查。
    "position": "TEXT",
    "stage": "TEXT",
}

_TABLE_COLUMNS = (
    "run_id",
    "request_hash",
    "status",
    "expert",
    "result_json",
    "usage_json",
    "error_code",
    "created_at",
    "updated_at",
    "requester",
    "project",
    "fingerprint",
    "input_tokens",
    "output_tokens",
    "position",
    "stage",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    run_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    expert TEXT NOT NULL,
    result_json TEXT,
    usage_json TEXT,
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    requester TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    position TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (requester, run_id)
)
"""


def db_path() -> Path:
    return data_dir() / DB_NAME


def request_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _migrate(conn: sqlite3.Connection) -> None:
    """补列，再把单列主键换成 (requester, run_id)。

    老库的 run_id 是 PRIMARY KEY，两个项目同名单号会被 INSERT OR IGNORE 吞掉。
    主键改不了，只能重建表；重建时按交集列拷贝，缺的列留默认值。
    """
    columns = {row[1] for row in conn.execute("PRAGMA table_info(executions)")}
    for column, kind in _MIGRATIONS.items():
        if column not in columns:
            conn.execute(f"ALTER TABLE executions ADD COLUMN {column} {kind}")
    info = list(conn.execute("PRAGMA table_info(executions)"))
    pk = [row[1] for row in sorted((r for r in info if r[5]), key=lambda r: r[5])]
    if pk == ["requester", "run_id"]:
        return
    present = [c for c in _TABLE_COLUMNS if c in {row[1] for row in info}]
    # 老库新加的列是 NULL，照原样搬会撞 NOT NULL 被 INSERT OR IGNORE 静默吞掉。
    # 所以按目标表的默认值兜一层，宁可留空串，也不丢历史记录。
    defaults = {
        "request_hash": "''",
        "status": "''",
        "expert": "''",
        "created_at": "''",
        "updated_at": "''",
        "requester": "''",
        "project": "''",
        "fingerprint": "''",
        "input_tokens": "0",
        "output_tokens": "0",
        "position": "''",
        "stage": "''",
    }
    pick = ", ".join(
        f"COALESCE({c}, {defaults[c]}) AS {c}" if c in defaults else c for c in present
    )
    conn.execute("DROP TABLE IF EXISTS executions_legacy")
    conn.execute("ALTER TABLE executions RENAME TO executions_legacy")
    conn.execute(_SCHEMA)
    conn.execute(
        f"INSERT OR IGNORE INTO executions ({', '.join(present)}) "
        f"SELECT {pick} FROM executions_legacy"
    )
    conn.execute("DROP TABLE executions_legacy")


def init_db() -> None:
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(_SCHEMA)
        _migrate(conn)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_exec_expert_time ON executions(expert, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_exec_fp ON executions(fingerprint, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_exec_requester ON executions(requester, created_at)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS gate_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                expert TEXT NOT NULL,
                requester TEXT NOT NULL DEFAULT '',
                project TEXT NOT NULL DEFAULT '',
                verdict TEXT NOT NULL,
                code TEXT NOT NULL,
                detail_json TEXT NOT NULL,
                at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gate_expert_at ON gate_events(expert, at)"
        )


def get(run_id: str, requester: str = "") -> dict[str, Any] | None:
    """按「调用方 + run_id」取记录。

    requester 为空表示不做租户限制，只为兼容既有调用（巡检、脚本、老测试）。
    对外入口一律带 requester，取不到就当作没有这笔，别把别人家的结论读出去。
    """
    sql = "SELECT * FROM executions WHERE run_id = ?"
    params: list[Any] = [run_id]
    if requester:
        sql += " AND requester = ?"
        params.append(requester)
    sql += " ORDER BY updated_at DESC LIMIT 1"
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(sql, params).fetchone()
    if row is None:
        return None
    result = dict(row)
    for key in ("result_json", "usage_json"):
        if result.get(key):
            result[key] = json.loads(result[key])
    return result


def put_pending(
    run_id: str,
    req_hash: str,
    expert: str,
    now: str,
    requester: str = "",
    project: str = "",
    fingerprint: str = "",
    position: str = "",
    stage: str = "",
) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO executions
               (run_id, request_hash, status, expert, requester, project, fingerprint,
                position, stage, created_at, updated_at)
               VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                req_hash,
                expert,
                requester,
                project,
                fingerprint,
                position,
                stage,
                now,
                now,
            ),
        )


def put_result(
    run_id: str,
    result: dict[str, Any],
    usage: dict[str, int],
    now: str,
    requester: str = "",
) -> None:
    sql = """UPDATE executions
             SET status='ok', result_json=?, usage_json=?,
                 input_tokens=?, output_tokens=?, updated_at=?
             WHERE run_id=?"""
    params: list[Any] = [
        json.dumps(result, ensure_ascii=False),
        json.dumps(usage),
        int(usage.get("input_tokens") or 0),
        int(usage.get("output_tokens") or 0),
        now,
        run_id,
    ]
    if requester:
        sql += " AND requester=?"
        params.append(requester)
    with sqlite3.connect(db_path()) as conn:
        conn.execute(sql, params)


def put_error(run_id: str, code: str, now: str, requester: str = "") -> None:
    """模型调用失败不改账本；execution 记状态与错误码，usage 留空。"""
    sql = "UPDATE executions SET status='error', error_code=?, updated_at=? WHERE run_id=?"
    params: list[Any] = [code, now, run_id]
    if requester:
        sql += " AND requester=?"
        params.append(requester)
    with sqlite3.connect(db_path()) as conn:
        conn.execute(sql, params)


# ---------- 窗口聚合：闸门读这些 ----------


def _rows(sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[sqlite3.Row]:
    """表还没建时返回空：首次部署、一条任务都没跑过的时候页面不该报错。"""
    try:
        with sqlite3.connect(db_path()) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def usage_since(since: str, expert: str = "", requester: str = "") -> dict[str, int]:
    """[since, 现在) 内的调用次数与 token 合计。时间条件下推 SQL，聚合交给库。"""
    sql = """SELECT COUNT(*) AS calls,
                    COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0) AS tokens
             FROM executions WHERE created_at >= ?"""
    params: list[Any] = [since]
    if expert:
        sql += " AND expert = ?"
        params.append(expert)
    if requester:
        sql += " AND requester = ?"
        params.append(requester)
    rows = _rows(sql, params)
    if not rows:
        return {"calls": 0, "tokens": 0}
    return {"calls": int(rows[0][0] or 0), "tokens": int(rows[0][1] or 0)}


def last_at(expert: str) -> str:
    rows = _rows("SELECT MAX(created_at) FROM executions WHERE expert = ?", (expert,))
    return str(rows[0][0] or "") if rows else ""


def consecutive_errors(expert: str, limit: int = 50) -> int:
    """从最近一条往前数连续的 error，遇到 ok/pending 就停。"""
    rows = _rows(
        "SELECT status FROM executions WHERE expert = ? ORDER BY created_at DESC LIMIT ?",
        (expert, limit),
    )
    count = 0
    for row in rows:
        if row[0] != "error":
            break
        count += 1
    return count


def count_fingerprint(fingerprint: str, since: str) -> int:
    rows = _rows(
        "SELECT COUNT(*) FROM executions WHERE fingerprint = ? AND created_at >= ?",
        (fingerprint, since),
    )
    return int(rows[0][0] or 0) if rows else 0


def history(since: str, limit: int = 5000) -> list[dict[str, Any]]:
    """草案模拟用：按时间升序取窗口内的执行记录，重放时一条条喂给规则。"""
    rows = _rows(
        """SELECT expert, project, requester, fingerprint, status, created_at,
                  COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) AS tokens
           FROM executions WHERE created_at >= ?
           ORDER BY created_at ASC LIMIT ?""",
        (since, limit),
    )
    return [dict(row) for row in rows]


# ---------- 闸门事件 ----------


def record_gate_event(
    run_id: str,
    expert: str,
    verdict: str,
    code: str,
    detail: dict[str, Any],
    at: str,
    requester: str = "",
    project: str = "",
) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """INSERT INTO gate_events
               (run_id, expert, requester, project, verdict, code, detail_json, at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                expert,
                requester,
                project,
                verdict,
                code,
                json.dumps(detail, ensure_ascii=False),
                at,
            ),
        )


def list_gate_events(limit: int = 50, project: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM gate_events"
    params: list[Any] = []
    if project:
        sql += " WHERE project = ?"
        params.append(project)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    out = []
    for row in _rows(sql, params):
        item = dict(row)
        try:
            item["detail"] = json.loads(item.pop("detail_json"))
        except ValueError:
            item["detail"] = {}
        out.append(item)
    return out


def last_breaker_at(expert: str) -> str:
    rows = _rows(
        "SELECT MAX(at) FROM gate_events WHERE expert = ? AND verdict = 'breaker'",
        (expert,),
    )
    return str(rows[0][0] or "") if rows else ""


def _parse(stamp: str) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def breaker_remaining(expert: str, cooldown_s: int, now: datetime) -> int:
    """熔断还剩几秒。0 表示已解除或从未熔断。"""
    started = _parse(last_breaker_at(expert))
    if started is None or cooldown_s <= 0:
        return 0
    elapsed = (now - started).total_seconds()
    return max(0, int(cooldown_s - elapsed))
