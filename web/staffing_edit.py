"""部门排班的写通道：给某个部门设置部长、添加/摘除专家座位。

正本在 08-staffing/<project>/<dept>.yaml。改的是 minister / experts 那几行，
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
import departments as department_defs  # noqa: E402

STAFFING_ROOT = REPO_ROOT / "08-staffing"
EXPERTS_DIR = REPO_ROOT / "06-experts"
DEPT_FILES = {"gm": "gm.yaml", "rd": "rd.yaml"}
# 部门清单来自 registry/departments.yaml，空部门首次配人时据此建一张空卡。
DEPARTMENTS = tuple(department_defs.ids())


class EditError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _path(project_id: str, dept: str, create: bool = False, requester: str = "web") -> Path:
    """按 project + dept 找到排班卡。

    create=True 时，标准部门还没有卡就建一张空卡——前端部门版图固定展示五个部门，
    空部门首次配人不能因为没卡而被拒；建卡同样走写通道留审计。
    """
    root = STAFFING_ROOT / project_id
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project_id or ""):
        raise EditError("PROJECT_ID_INVALID", project_id)
    if not re.fullmatch(r"[a-z0-9_-]+", dept or ""):
        raise EditError("DEPT_ID_INVALID", dept)
    for card in sorted(root.glob("*.yaml")):
        spec = yaml.safe_load(card.read_text(encoding="utf-8")) or {}
        if str(spec.get("project")) == project_id and str(spec.get("dept", card.stem)) == dept:
            return card
    if create and dept in DEPARTMENTS:
        blank = (
            f"project: {project_id}\n"
            f"dept: {dept}\n"
            "minister: \n"
            "experts: []\n"
            "status: active\n"
        )
        card = root / f"{dept}.yaml"
        _write(card, blank, requester, "staffing.create", f"{project_id}/{dept}")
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


def _replace_minister_line(text: str, minister_id: str) -> str:
    """只替换 minister: xxx 这一行，保留其它字段和注释。"""
    line = f"minister: {minister_id}"
    if re.search(r"^minister:\s*", text, flags=re.MULTILINE):
        return re.sub(r"^minister:\s*.*$", lambda _m: line, text, count=1, flags=re.MULTILINE)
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


def _check_registered(expert_id: str) -> None:
    """部长必须在注册表登记——bootstrap 自检核这一条，没登记的上岗也会派不出活。"""
    reg = REPO_ROOT / "07-assets" / "registry" / "registry.yaml"
    data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    ids = {
        str(a.get("id"))
        for a in (data.get("assets") or [])
        if a.get("kind") == "expert"
    }
    if expert_id not in ids:
        raise EditError("EXPERT_NOT_REGISTERED", f"{expert_id} 未登记注册表")


def owner_of(expert_id: str) -> list[str]:
    """专家卡上声明的归属项目（used_by）。空表示还没归属任何人。"""
    path = EXPERTS_DIR / expert_id / "expert.md"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if not text.startswith("---"):
        return []
    parts = text.split("---", 2)
    if len(parts) < 3:
        return []
    front = yaml.safe_load(parts[1]) or {}
    return [str(x).strip() for x in (front.get("used_by") or []) if str(x).strip()]


def _check_owner(project_id: str, expert_id: str, dept: str = "", role: str = "") -> None:
    """人必须是这个项目自己的。

    卡上 used_by 写着别的项目，就是借人：他不在本项目的发牌名单里，调一次 403，
    结论还会落到别人头上。自检能事后报出来，但排班这一层要当场拒绝——
    否则页面上安排得下去，活却干不了。

    例外：部门固定部长是公司级常设岗，允许跨项目担任同一部门部长；专家席不豁免。
    """
    used_by = owner_of(expert_id)
    if not used_by or project_id in used_by:
        return
    if role == "minister" and department_defs.is_default_minister(dept, expert_id):
        return
    raise EditError(
        "EXPERT_BORROWED",
        f"{expert_id} 归属 {'/'.join(used_by)}，不属于 {project_id}",
    )


def set_minister(
    project_id: str, dept: str, expert_id: str, requester: str = "web"
) -> dict[str, Any]:
    """更换部门部长。

    同名专家若在本部门在岗，一并从 experts 摘掉——一人不能既管人又做事，
    bootstrap 的 SEAT_CONFLICT 也会拦这种情况。旧部长只卸任，不自动转专家。
    """
    expert_id = _check_expert(expert_id)
    _check_registered(expert_id)
    _check_owner(project_id, expert_id, dept, "minister")
    card = _path(project_id, dept, create=True, requester=requester)
    spec = _read(card)
    old = str(spec.get("minister") or "")
    experts = [str(x) for x in (spec.get("experts") or [])]
    if expert_id == old:
        return {"dept": dept, "minister": expert_id, "changed": False}

    removed = expert_id in experts
    if removed:
        experts = [x for x in experts if x != expert_id]
    text = _replace_minister_line(card.read_text(encoding="utf-8"), expert_id)
    if removed:
        text = _replace_experts_line(text, experts)
    _write(card, text, requester, "staffing.set_minister", f"{project_id}/{dept}:{expert_id}")
    return {
        "dept": dept,
        "minister": expert_id,
        "previous": old,
        "changed": True,
        "removed_from_experts": removed,
    }


def add_expert(project_id: str, dept: str, expert_id: str, requester: str = "web") -> dict[str, Any]:
    """把一位已存在的专家加到部门座位上。重复添加直接返回现状，不重复写盘。"""
    expert_id = _check_expert(expert_id)
    if expert_id in set(department_defs.ministers().values()):
        raise EditError("IS_MINISTER", "部门固定部长不进专家席")
    _check_owner(project_id, expert_id, dept, "expert")
    card = _path(project_id, dept, create=True, requester=requester)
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
