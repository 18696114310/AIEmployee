"""execution 记录与 token 账本。run_id 是唯一幂等键，重复提交不重复调模型。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from config import data_dir

DB_NAME = "execution.sqlite3"


def db_path() -> Path:
    return data_dir() / DB_NAME


def request_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def init_db() -> None:
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS executions (
                run_id TEXT PRIMARY KEY,
                request_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                expert TEXT NOT NULL,
                result_json TEXT,
                usage_json TEXT,
                error_code TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def get(run_id: str) -> dict[str, Any] | None:
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM executions WHERE run_id = ?", (run_id,)
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    for key in ("result_json", "usage_json"):
        if result.get(key):
            result[key] = json.loads(result[key])
    return result


def put_pending(run_id: str, req_hash: str, expert: str, now: str) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO executions
               (run_id, request_hash, status, expert, created_at, updated_at)
               VALUES (?, ?, 'pending', ?, ?, ?)""",
            (run_id, req_hash, expert, now, now),
        )


def put_result(run_id: str, result: dict[str, Any], usage: dict[str, int], now: str) -> None:
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            """UPDATE executions SET status='ok', result_json=?, usage_json=?, updated_at=?
               WHERE run_id=?""",
            (json.dumps(result, ensure_ascii=False), json.dumps(usage), now, run_id),
        )


def put_error(run_id: str, code: str, now: str) -> None:
    """模型调用失败不改账本；execution 记状态，usage 留空。"""
    with sqlite3.connect(db_path()) as conn:
        conn.execute(
            "UPDATE executions SET status='error', error_code=?, updated_at=? WHERE run_id=?",
            (code, now, run_id),
        )
