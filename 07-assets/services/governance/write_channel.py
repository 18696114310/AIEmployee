"""单一写通道。有副作用的写入先追加审计 pending，写完再追加 committed。"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (REPO_ROOT.parent / "aiemployee-data").resolve()


def audit_path() -> Path:
    return data_dir() / "audit.log"


def authorization_path() -> Path:
    return data_dir() / "authorizations.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def authorize(authorization: str, target_pattern: str, granted_by: str = "Owner") -> dict[str, Any]:
    """Owner 回编号后登记授权记录。这个动作本身也进审计。"""
    record = {
        "authorization": authorization,
        "target_pattern": target_pattern,
        "granted_by": granted_by,
        "at": _now(),
    }
    _append(authorization_path(), record)
    _append(audit_path(), {"kind": "authorization", **record})
    return record


def _authorized(authorization: str, target: str) -> bool:
    if not authorization_path().exists():
        return False
    with authorization_path().open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("authorization") == authorization and record.get(
                "target_pattern", ""
            ) in target:
                return True
    return False


def write_guarded(op: dict[str, Any]) -> dict[str, Any]:
    """op: target, payload, risk(low/high), requester, authorization。"""
    op_id = uuid.uuid4().hex[:12]
    target = str(op["target"])
    risk = op.get("risk", "low")

    if risk == "high":
        if not op.get("authorization") or not _authorized(op["authorization"], target):
            return {"op_id": op_id, "status": "AUTHORIZATION_REQUIRED", "written_at": None}

    base = {
        "op_id": op_id,
        "target": target,
        "risk": risk,
        "requester": op.get("requester", ""),
        "authorization": op.get("authorization", ""),
        **(op.get("extra") or {}),
    }
    _append(audit_path(), {"status": "pending", "at": _now(), **base})

    try:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(op.get("payload", "")), encoding="utf-8")
    except Exception as exc:
        _append(audit_path(), {"status": "failed", "at": _now(), "error": str(exc), **base})
        return {"op_id": op_id, "status": "WRITE_FAILED", "written_at": None}

    written_at = _now()
    _append(audit_path(), {"status": "committed", "at": written_at, **base})
    return {"op_id": op_id, "status": "committed", "written_at": written_at}


def delete_guarded(op: dict[str, Any]) -> dict[str, Any]:
    """删除文件或目录，同样先记 pending 审计，删完记 committed / failed。"""
    op_id = uuid.uuid4().hex[:12]
    target = str(op["target"])
    risk = op.get("risk", "low")

    if risk == "high":
        if not op.get("authorization") or not _authorized(op["authorization"], target):
            return {"op_id": op_id, "status": "AUTHORIZATION_REQUIRED", "deleted_at": None}

    base = {
        "op_id": op_id,
        "target": target,
        "risk": risk,
        "requester": op.get("requester", ""),
        "authorization": op.get("authorization", ""),
        **(op.get("extra") or {}),
    }
    _append(audit_path(), {"status": "pending", "at": _now(), **base})

    try:
        path = Path(target)
        if path.is_dir():
            import shutil

            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except Exception as exc:
        _append(audit_path(), {"status": "failed", "at": _now(), "error": str(exc), **base})
        return {"op_id": op_id, "status": "DELETE_FAILED", "deleted_at": None}

    deleted_at = _now()
    _append(audit_path(), {"status": "committed", "at": deleted_at, **base})
    return {"op_id": op_id, "status": "committed", "deleted_at": deleted_at}
