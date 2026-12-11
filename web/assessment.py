"""考核分：自动算基线 + 部长手动覆盖。

基线只从已有留痕算，不新增埋点、不靠人填：
  - 交付量  flow_steps 里这位专家在项目内做完的步骤数
  - 时效    从流程建立到该步派单的时长，取平均；越短越好
  - 质量    执行置信度均值，再按任务评审打回(block/revise)扣分
三项按可采集项重新分配权重后加权平均。部长可以手动覆盖，
覆盖写进 08-staffing/<project>/assessment.yaml 并逐条走审计；
最终分有覆盖用覆盖，没有就用基线。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
GOVERNANCE_DIR = REPO_ROOT / "07-assets" / "services" / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))

from write_channel import write_guarded  # noqa: E402

STAFFING_ROOT = REPO_ROOT / "08-staffing"
CONFIG_PATH = REPO_ROOT / "07-assets" / "registry" / "assessment.yaml"

# 缺省口径。 registry/assessment.yaml 里可以改，改完即时生效，不用动代码。
DEFAULTS: dict[str, Any] = {
    "weights": {"delivery": 0.4, "timeliness": 0.3, "quality": 0.3},
    "targets": {"completed_steps": 10, "sla_hours": 48},
    "penalty": {"revise": 10, "block": 30},
    "quality_fallback": 80,  # 没有置信度、只有评审结果时的中性起评分
}


class EditError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _data_dir() -> Path:
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (REPO_ROOT.parent / "aiemployee-data").resolve()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_config() -> dict[str, Any]:
    """读口径配置。缺项的用缺省补齐，避免配置文件写一半就把页面搞崩。"""
    raw = _yaml(CONFIG_PATH)
    cfg = json.loads(json.dumps(DEFAULTS))  # 深拷贝
    for key in ("weights", "targets", "penalty"):
        if isinstance(raw.get(key), dict):
            cfg[key].update({k: v for k, v in raw[key].items() if k in cfg[key]})
    if isinstance(raw.get("quality_fallback"), (int, float)):
        cfg["quality_fallback"] = raw["quality_fallback"]
    return cfg


def _rows(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql, params)]
        except sqlite3.OperationalError:
            return []


def _hours_between(start: Any, end: Any) -> float | None:
    def parse(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    a, b = parse(start), parse(end)
    if a is None or b is None:
        return None
    delta = (b - a).total_seconds() / 3600
    return delta if delta >= 0 else None


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def _project_path(project_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project_id or ""):
        raise EditError("PROJECT_ID_INVALID", project_id)
    return STAFFING_ROOT / project_id / "assessment.yaml"


def _overrides(project_id: str) -> dict[str, Any]:
    spec = _yaml(_project_path(project_id))
    raw = spec.get("overrides") or {}
    return raw if isinstance(raw, dict) else {}


def _ministers(project_id: str) -> set[str]:
    """只有本项目在岗的部长能覆盖，避免谁都能改分。"""
    out: set[str] = set()
    for card in sorted((STAFFING_ROOT / project_id).glob("*.yaml")):
        spec = _yaml(card)
        if str(spec.get("project") or "") != project_id:
            continue
        if spec.get("minister"):
            out.add(str(spec["minister"]))
    return out


def _history(project_id: str, expert_id: str, limit: int = 10) -> list[dict[str, Any]]:
    """覆盖历史从审计里读，不另存一份，保证和写入流水一致。"""
    path = _data_dir() / "audit.log"
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("status") != "committed" or record.get("action") != "assessment.override":
            continue
        if expert_id not in str(record.get("subject") or ""):
            continue
        out.append(
            {
                "score": record.get("score"),
                "reason": record.get("reason", ""),
                "by": record.get("by", ""),
                "at": record.get("at", ""),
                "op_id": record.get("op_id", ""),
            }
        )
    return list(reversed(out))[:limit]


def baseline(project_id: str, expert_id: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """从流程库、任务库、执行库算自动基线。没有数据的维度如实标未采集。"""
    cfg = cfg or load_config()
    db = _data_dir() / "taskdb.sqlite3"
    exec_db = _data_dir() / "execution.sqlite3"
    weights = cfg["weights"]
    targets = cfg["targets"]
    penalty = cfg["penalty"]

    # 交付量：这位专家做完的流程步数
    rows = _rows(
        db,
        """SELECT COUNT(*) AS n FROM flow_steps s
             JOIN flow_runs r ON r.run_id = s.run_id
            WHERE r.project = ? AND s.expert = ? AND s.status = 'done'""",
        (project_id, expert_id),
    )
    done = int(rows[0]["n"] or 0) if rows else 0
    target_steps = max(1, int(targets.get("completed_steps", 10)))
    delivery = _clamp(done / target_steps * 100)

    # 时效：流程建立到该步派单的平均小时数
    rows = _rows(
        db,
        """SELECT r.created_at AS started, s.dispatched_at AS dispatched
             FROM flow_steps s JOIN flow_runs r ON r.run_id = s.run_id
            WHERE r.project = ? AND s.expert = ? AND s.status = 'done'
              AND s.dispatched_at IS NOT NULL""",
        (project_id, expert_id),
    )
    durations = [h for r in rows if (h := _hours_between(r["started"], r["dispatched"])) is not None]
    sla = max(1.0, float(targets.get("sla_hours", 48)))
    avg_hours = round(sum(durations) / len(durations), 2) if durations else None
    timeliness = _clamp((1 - avg_hours / sla) * 100) if avg_hours is not None else None

    # 质量：置信度均值 - 评审扣分
    rows = _rows(
        exec_db,
        "SELECT result_json FROM executions WHERE expert = ? AND status = 'ok'",
        (expert_id,),
    )
    confidences: list[float] = []
    for row in rows:
        try:
            value = json.loads(row["result_json"] or "{}").get("confidence")
            if isinstance(value, (int, float)):
                confidences.append(float(value))
        except (ValueError, TypeError):
            continue
    rows = _rows(
        db,
        """SELECT e.payload_json FROM events e JOIN tasks t ON t.id = e.task_id
            WHERE t.project = ? AND t.worker = ? AND e.kind = 'reviewed'""",
        (project_id, expert_id),
    )
    revised = blocked = 0
    for row in rows:
        try:
            decision = str(json.loads(row["payload_json"] or "{}").get("decision") or "")
        except (ValueError, TypeError):
            continue
        if decision == "revise":
            revised += 1
        elif decision == "block":
            blocked += 1
    confidence = round(sum(confidences) / len(confidences), 2) if confidences else None
    if confidence is not None:
        quality = confidence * 100
    elif revised or blocked:
        quality = float(cfg.get("quality_fallback", 80))
    else:
        quality = None
    if quality is not None:
        quality = _clamp(
            quality - revised * float(penalty.get("revise", 10)) - blocked * float(penalty.get("block", 30))
        )

    raw_scores = {
        "delivery": delivery,
        "timeliness": timeliness,
        "quality": quality,
    }
    details = {
        "delivery": f"完成 {done} 步 / 目标 {target_steps} 步",
        "timeliness": (
            f"平均 {avg_hours} 小时 / 时限 {sla:g} 小时" if avg_hours is not None else "没有派单时长记录"
        ),
        "quality": (
            f"置信度 {confidence} · 打回 {revised} 次 · 否决 {blocked} 次"
            if confidence is not None or revised or blocked
            else "没有置信度或评审记录"
        ),
    }
    labels = {"delivery": "交付量", "timeliness": "时效", "quality": "质量"}
    components: list[dict[str, Any]] = []
    total_weight = 0.0
    weighted = 0.0
    for key in ("delivery", "timeliness", "quality"):
        value = raw_scores[key]
        collected = value is not None
        weight = float(weights.get(key, 0))
        components.append(
            {
                "key": key,
                "label": labels[key],
                "score": round(value, 1) if collected else None,
                "weight": weight,
                "collected": collected,
                "detail": details[key],
            }
        )
        if collected:
            total_weight += weight
            weighted += value * weight
    score = round(weighted / total_weight, 1) if total_weight > 0 else None
    return {
        "score": score,
        "components": components,
        "evidence": {
            "completed_steps": done,
            "avg_hours": avg_hours,
            "confidence": confidence,
            "revised": revised,
            "blocked": blocked,
        },
    }


def score(project_id: str, expert_id: str, with_history: bool = False) -> dict[str, Any]:
    """基线 + 覆盖 => 最终分。覆盖只影响最终分，基线明细原样保留供复核。"""
    cfg = load_config()
    base = baseline(project_id, expert_id, cfg)
    override = _overrides(project_id).get(expert_id)
    if isinstance(override, dict) and isinstance(override.get("score"), (int, float)):
        override = {
            "score": float(override["score"]),
            "reason": str(override.get("reason") or ""),
            "by": str(override.get("by") or ""),
            "at": str(override.get("at") or ""),
        }
    else:
        override = None
    result: dict[str, Any] = {
        "expert": expert_id,
        "project": project_id,
        "baseline": base["score"],
        "components": base["components"],
        "evidence": base["evidence"],
        "override": override,
        "final": override["score"] if override else base["score"],
        "final_source": "override" if override else ("baseline" if base["score"] is not None else "none"),
    }
    if with_history:
        result["history"] = _history(project_id, expert_id)
    return result


def override_score(
    project_id: str,
    expert_id: str,
    value: Any,
    reason: str,
    by: str,
    requester: str = "web",
) -> dict[str, Any]:
    """部长手动覆盖。分值 0-100，必须写理由，写入走审计。"""
    path = _project_path(project_id)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", expert_id or ""):
        raise EditError("EXPERT_ID_INVALID", expert_id)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EditError("SCORE_INVALID", "分数要是 0-100 的数字")
    score_value = round(float(value), 1)
    if not 0 <= score_value <= 100:
        raise EditError("SCORE_OUT_OF_RANGE", "分数要在 0-100 之间")
    reason = str(reason or "").strip()
    if not reason:
        raise EditError("REASON_REQUIRED", "覆盖要写理由，方便日后复核")
    by = str(by or "").strip()
    if by not in _ministers(project_id):
        raise EditError("NOT_MINISTER", f"{by or '(空)'} 不是本项目的在岗部长")

    spec = _yaml(path)
    overrides = _overrides(project_id)
    entered_at = _now_iso()
    overrides[expert_id] = {
        "score": score_value,
        "reason": reason,
        "by": by,
        "at": entered_at,
    }
    spec["kind"] = "assessment"
    spec["overrides"] = overrides
    payload = yaml.safe_dump(spec, allow_unicode=True, sort_keys=False)
    receipt = write_guarded(
        {
            "target": str(path),
            "payload": payload,
            "risk": "low",
            "requester": requester,
            "extra": {
                "action": "assessment.override",
                "subject": f"{project_id}:{expert_id}",
                "score": score_value,
                "reason": reason,
                "by": by,
                "at": entered_at,
            },
        }
    )
    if receipt.get("status") != "committed":
        raise EditError("WRITE_FAILED", str(receipt.get("status")))
    return score(project_id, expert_id, with_history=True)


def clear_override(project_id: str, expert_id: str, by: str, requester: str = "web") -> dict[str, Any]:
    """撤销覆盖，回到自动基线。撤销同样留审计。"""
    path = _project_path(project_id)
    by = str(by or "").strip()
    if by not in _ministers(project_id):
        raise EditError("NOT_MINISTER", f"{by or '(空)'} 不是本项目的在岗部长")
    overrides = _overrides(project_id)
    if expert_id not in overrides:
        return score(project_id, expert_id, with_history=True)
    overrides.pop(expert_id, None)
    spec = _yaml(path)
    spec["kind"] = "assessment"
    spec["overrides"] = overrides
    receipt = write_guarded(
        {
            "target": str(path),
            "payload": yaml.safe_dump(spec, allow_unicode=True, sort_keys=False),
            "risk": "low",
            "requester": requester,
            "extra": {
                "action": "assessment.clear",
                "subject": f"{project_id}:{expert_id}",
                "by": by,
                "at": _now_iso(),
            },
        }
    )
    if receipt.get("status") != "committed":
        raise EditError("WRITE_FAILED", str(receipt.get("status")))
    return score(project_id, expert_id, with_history=True)
