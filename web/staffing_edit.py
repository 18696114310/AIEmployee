"""部门排班的写通道：给某个部门添加/摘除专家座位。

正本在 08-staffing/<project>/<dept>.yaml。改的是 experts 列表那一行，
其余字段与注释原样保留，避免整份 dump 冲掉人写的格式。
所有写走 write_guarded(risk="low")：免授权编号，但 pending / committed 两条审计照写。
"""
from __future__ import annotations

import re
import sys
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
EXPERTS_DIR = REPO_ROOT / "06-experts"
DEPT_FILES = {"gm": "gm.yaml", "rd": "rd.yaml"}


class EditError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _path(project_id: str, dept: str) -> Path:
    """按 project + dept 找到排班卡；只接受项目目录内已存在的 yaml。"""
    root = STAFFING_ROOT / project_id
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project_id or ""):
        raise EditError("PROJECT_ID_INVALID", project_id)
    if not re.fullmatch(r"[a-z0-9_-]+", dept or ""):
        raise EditError("DEPT_ID_INVALID", dept)
    for card in sorted(root.glob("*.yaml")):
        spec = yaml.safe_load(card.read_text(encoding="utf-8")) or {}
        if str(spec.get("project")) == project_id and str(spec.get("dept", card.stem)) == dept:
            return card
    raise EditError("DEPT_NOT_FOUND", f"{project_id}/{dept}")


def _read(card: Path) -> dict[str, Any]:
    return yaml.safe_load(card.read_text(encoding="utf-8")) or {}


def _replace_experts_line(text: str, ids: list[str]) -> str:
    """只替换 experts: [...] 这一行，保留其它字段和注释。"""
    line = "experts: [" + ", ".join(ids) + "]"
    if re.search(r"^experts:\s*", text, flags=re.MULTILINE):
        return re.sub(r"^experts:\s*.*$", lambda _m: line, text, count=1, flags=re.MULTILINE)
    # 没有该字段时，追加到末尾
    return text.rstrip("\n") + "\n" + line + "\n"


def _write(card: Path, text: str, requester: str, action: str, subject: str) -> None:
    receipt = write_guarded(
        {
            "target": str(card),
            "payload": text,
            "risk": "low",
            "requester": requester,
            "extra": {"action": action, "subject": subject, "at": _now_iso()},
        }
    )
    if receipt.get("status") != "committed":
        raise EditError("WRITE_FAILED", str(receipt.get("status")))


def _check_expert(expert_id: str) -> str:
    expert_id = str(expert_id or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", expert_id):
        raise EditError("EXPERT_ID_INVALID", expert_id)
    if not (EXPERTS_DIR / expert_id / "expert.md").exists():
        raise EditError("EXPERT_NOT_FOUND", expert_id)
    return expert_id


def add_expert(project_id: str, dept: str, expert_id: str, requester: str = "web") -> dict[str, Any]:
    """把一位已存在的专家加到部门座位上。重复添加直接返回现状，不重复写盘。"""
    expert_id = _check_expert(expert_id)
    card = _path(project_id, dept)
    spec = _read(card)
    experts = [str(x) for x in (spec.get("experts") or [])]
    minister = str(spec.get("minister") or "")
    if expert_id in experts:
        return {"dept": dept, "experts": experts, "changed": False}
    if expert_id == minister:
        raise EditError("IS_MINISTER", "这位专家是本部门部长，不必再加为专家")
    experts.append(expert_id)
    text = _replace_experts_line(
        card.read_text(encoding="utf-8"), experts
    )
    _write(card, text, requester, "staffing.add_expert", f"{project_id}/{dept}:{expert_id}")
    return {"dept": dept, "experts": experts, "changed": True}


def remove_expert(project_id: str, dept: str, expert_id: str, requester: str = "web") -> dict[str, Any]:
    """从部门摘掉一个专家座位。人和资产都不删，只是不在本部门上岗。"""
    expert_id = str(expert_id or "").strip()
    card = _path(project_id, dept)
    spec = _read(card)
    experts = [str(x) for x in (spec.get("experts") or [])]
    if expert_id not in experts:
        return {"dept": dept, "experts": experts, "changed": False}
    experts = [x for x in experts if x != expert_id]
    text = _replace_experts_line(card.read_text(encoding="utf-8"), experts)
    _write(card, text, requester, "staffing.remove_expert", f"{project_id}/{dept}:{expert_id}")
    return {"dept": dept, "experts": experts, "changed": True}
