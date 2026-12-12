"""任务队列与变数采集。SQLite WAL + BEGIN IMMEDIATE 保证一个任务只被领一次。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVICE_DIR = Path(__file__).resolve().parent
GOVERNANCE_DIR = SERVICE_DIR.parent / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))
from write_channel import write_guarded  # noqa: E402

REPO_ROOT = SERVICE_DIR.parents[2]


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
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                project TEXT NOT NULL,
                title TEXT NOT NULL,
                acceptance_json TEXT NOT NULL,
                status TEXT NOT NULL,
                worker TEXT,
                severity TEXT NOT NULL DEFAULT 'minor',
                result_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                at TEXT NOT NULL
            )
            """
        )


def append_event(task_id: str, kind: str, payload: dict[str, Any]) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "INSERT INTO events (task_id, kind, payload_json, at) VALUES (?, ?, ?, ?)",
            (task_id, kind, json.dumps(payload, ensure_ascii=False), _now()),
        )


def create_task(
    task_id: str,
    project: str,
    title: str,
    acceptance: list[str] | None = None,
    severity: str = "minor",
    worker: str | None = None,
) -> dict[str, Any]:
    """写任务库并留痕。状态为 assigned（已指派）或 pending（待认领）。"""
    init_db()
    now = _now()
    status = "assigned" if worker else "pending"
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """INSERT INTO tasks
               (id, project, title, acceptance_json, status, worker, severity, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                task_id,
                project,
                title,
                json.dumps(acceptance or [], ensure_ascii=False),
                status,
                worker,
                severity,
                now,
                now,
            ),
        )
    append_event(task_id, "created", {"status": status, "worker": worker})
    return {"task_id": task_id, "status": status}


def create_review_task(
    task_id: str,
    project: str,
    title: str,
    acceptance: list[str] | None = None,
    expert: str = "",
    run_id: str = "",
) -> dict[str, Any]:
    """结论置信度不够时开一条待复核任务：部长看得见，能认领、能关。

    与 create_task 的区别只在初始状态。结论已经出来了，等的不是干活，
    而是有人看一眼，所以直接进 review_pending，不当成待认领的活。
    """
    init_db()
    now = _now()
    items = list(acceptance or [])
    items.append(
        f"结论置信度低于复核线，原始 run_id：{run_id}" if run_id else "结论置信度低于复核线"
    )
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO tasks
               (id, project, title, acceptance_json, status, worker, severity, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'review_pending', ?, 'major', ?, ?)""",
            (
                task_id,
                project,
                title,
                json.dumps(items, ensure_ascii=False),
                expert or None,
                now,
                now,
            ),
        )
    append_event(task_id, "created", {"status": "review_pending", "worker": expert})
    return {"task_id": task_id, "status": "review_pending"}


def claim(worker: str) -> dict[str, Any] | None:
    """一个事务里查状态 + 置 in_progress，两人同时领只有一个成功。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT id FROM tasks
               WHERE status IN ('assigned', 'pending') AND (worker IS NULL OR worker = ?)
               ORDER BY created_at LIMIT 1""",
            (worker,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        task_id = row[0]
        conn.execute(
            "UPDATE tasks SET status='in_progress', worker=?, updated_at=? WHERE id=?",
            (worker, _now(), task_id),
        )
        receipt = {
            "task_id": task_id,
            "worker": worker,
            "status": "in_progress",
            "claimed_at": _now(),
        }
        conn.commit()
    append_event(task_id, "claimed", {"worker": worker})
    return receipt


def get_task(task_id: str) -> dict[str, Any] | None:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["acceptance"] = json.loads(result.pop("acceptance_json"))
    if result.get("result_json"):
        result["result"] = json.loads(result.pop("result_json"))
    return result


def _set_status(task_id: str, status: str) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "UPDATE tasks SET status=?, updated_at=? WHERE id=?", (status, _now(), task_id)
        )


def complete(task_id: str, result: dict[str, Any]) -> bool:
    """交付：写工件快照、留痕；严重结果进评审，不直接结案。"""
    init_db()
    task = get_task(task_id)
    if task is None:
        return False
    if task["status"] != "in_progress":
        return False
    if not result.get("artifact"):
        return False

    severity = task.get("severity", "minor")
    status = "review_pending" if severity in ("major", "critical") else "completed"
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "UPDATE tasks SET status=?, result_json=?, updated_at=? WHERE id=?",
            (status, json.dumps(result, ensure_ascii=False), _now(), task_id),
        )

    snapshot_dir = data_dir() / "09-tasks"
    snapshot = write_guarded(
        {
            "target": str(snapshot_dir / f"{task_id}.json"),
            "payload": json.dumps(
                {"task_id": task_id, "result": result, "severity": severity}, ensure_ascii=False
            ),
            "risk": "low",
            "requester": "task-system",
        }
    )
    if snapshot["status"] != "committed":
        return False
    append_event(task_id, "completed", {"severity": severity, "status": status})
    return True


def review(task_id: str, decision: str, comment: str = "") -> bool:
    """peer-review 裁决：approve 结案，revise 打回原作者，block 关闭。"""
    task = get_task(task_id)
    if task is None or task["status"] != "review_pending":
        return False
    if decision not in ("approve", "revise", "block"):
        return False
    if decision == "revise" and not comment:
        return False
    status = {"approve": "completed", "revise": "pending", "block": "blocked"}[decision]
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "UPDATE tasks SET status=?, worker=CASE WHEN ?='revise' THEN NULL ELSE worker END, updated_at=? WHERE id=?",
            (status, decision, _now(), task_id),
        )
    append_event(task_id, "reviewed", {"decision": decision, "comment": comment})
    return True


def events(task_id: str) -> list[dict[str, Any]]:
    """事件流，供基线与实际的比对。"""
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT kind, payload_json, at FROM events WHERE task_id=? ORDER BY id", (task_id,)
        ).fetchall()
    return [
        {"kind": r["kind"], "payload": json.loads(r["payload_json"]), "at": r["at"]}
        for r in rows
    ]
