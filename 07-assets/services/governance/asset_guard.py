"""资产变更守门：只读地算影响面、查引用完整性。

编辑资产时先问这里：谁在引用它、删了会断什么、used_by 是否指向不存在的人或项目。
本模块不改任何文件；写动作仍由各编辑入口只改自己那部分并记审计。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSETS_DIR = REPO_ROOT / "07-assets"
REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
EXPERTS_DIR = REPO_ROOT / "06-experts"
STAFFING_DIR = REPO_ROOT / "08-staffing"
PROJECTS_DIR = REPO_ROOT / "10-projects"
POSITIONS_DIR = ASSETS_DIR / "positions"
DEPARTMENTS_PATH = ASSETS_DIR / "registry" / "departments.yaml"


def _yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def load_registry() -> dict[str, Any]:
    data = _yaml(REGISTRY_PATH)
    data.setdefault("assets", [])
    return data


def registry_entries() -> list[dict[str, Any]]:
    return [a for a in load_registry().get("assets", []) if isinstance(a, dict)]


def entry_of(asset_id: str) -> dict[str, Any] | None:
    for entry in registry_entries():
        if str(entry.get("id")) == asset_id:
            return entry
    return None


def expert_ids() -> set[str]:
    return {
        str(a.get("id")) for a in registry_entries() if a.get("kind") == "expert"
    } | {p.parent.name for p in EXPERTS_DIR.glob("*/expert.md")}


def registered_expert_ids() -> set[str]:
    return {str(a.get("id")) for a in registry_entries() if a.get("kind") == "expert"}


def project_ids() -> set[str]:
    out: set[str] = set()
    for card in PROJECTS_DIR.glob("*/service.yaml"):
        spec = _yaml(card)
        out.add(str(spec.get("id") or card.parent.name))
    return out


def _table_steps(sop_path: Path) -> list[dict[str, Any]]:
    body = sop_path / "SOP.md"
    if not body.exists():
        return []
    steps: list[dict[str, Any]] = []
    for line in body.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not cells[0].isdigit():
            continue
        steps.append({"step": int(cells[0]), "expert": cells[1], "question": cells[2]})
    return steps


def sop_references() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in registry_entries():
        if entry.get("kind") != "sop":
            continue
        sop_id = str(entry.get("id") or "")
        base = str(entry.get("path") or "")
        if not base:
            continue
        for step in _table_steps(REPO_ROOT / base):
            out.append({"sop": sop_id, "step": step["step"], "expert": step["expert"]})
    return out


def staffing_seats() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not STAFFING_DIR.exists():
        return out
    for card in sorted(STAFFING_DIR.glob("*/*.yaml")):
        spec = _yaml(card)
        out.append(
            {
                "project": str(spec.get("project") or card.parent.name),
                "dept": str(spec.get("dept") or card.stem),
                "minister": str(spec.get("minister") or ""),
                "experts": [str(x) for x in (spec.get("experts") or [])],
            }
        )
    return out


def position_cards() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not POSITIONS_DIR.exists():
        return out
    for card in sorted(POSITIONS_DIR.glob("*.yaml")):
        spec = _yaml(card)
        out.append(
            {
                "id": str(spec.get("id") or card.stem),
                "project": str(spec.get("project") or ""),
                "dept": str(spec.get("dept") or ""),
                "stage": str(spec.get("stage") or ""),
                "expert": str(spec.get("expert") or ""),
            }
        )
    return out


def departments() -> list[dict[str, Any]]:
    return [d for d in (_yaml(DEPARTMENTS_PATH).get("departments") or []) if isinstance(d, dict)]


def inspect(asset_id: str) -> dict[str, Any]:
    """返回该资产被谁引用。只读，用来编辑前预览影响面与删除前拦截。"""
    entry = entry_of(asset_id)
    if entry is None:
        return {"status": "FAIL", "code": "ASSET_NOT_FOUND", "message": f"资产不存在：{asset_id}"}
    kind = str(entry.get("kind") or "")
    projects = project_ids()
    names = {str(a.get("id")): str(a.get("name") or a.get("id")) for a in registry_entries()}
    affected: dict[str, list[str]] = {
        "staffing": [],
        "positions": [],
        "sops": [],
        "assets": [],
        "departments": [],
        "projects": [],
    }
    if kind == "expert":
        for seat in staffing_seats():
            if seat["minister"] == asset_id:
                affected["staffing"].append(f"{seat['project']}/{seat['dept']}（部长）")
            if asset_id in seat["experts"]:
                affected["staffing"].append(f"{seat['project']}/{seat['dept']}（专家）")
        for pos in position_cards():
            if pos["expert"] == asset_id:
                affected["positions"].append(pos["id"])
        for ref in sop_references():
            if ref["expert"] == asset_id:
                affected["sops"].append(f"{ref['sop']} 第 {ref['step']} 步")
        for other in registry_entries():
            if str(other.get("id")) == asset_id:
                continue
            if asset_id in [str(x) for x in (other.get("used_by") or [])]:
                affected["assets"].append(str(other.get("id")))
        for dept in departments():
            if str(dept.get("minister") or "") == asset_id:
                affected["departments"].append(str(dept.get("name") or dept.get("id")))
    else:
        used_by = [str(x) for x in (entry.get("used_by") or []) if str(x).strip()]
        for item in used_by:
            if item in projects:
                affected["projects"].append(item)
            else:
                affected["assets"].append(item)
        for scope in entry.get("scope") or []:
            if str(scope) in projects:
                affected["projects"].append(str(scope))
    return {
        "status": "PASS",
        "id": asset_id,
        "kind": kind,
        "name": str(entry.get("name") or names.get(asset_id) or asset_id),
        "affected": {k: list(dict.fromkeys(v)) for k, v in affected.items() if v},
    }


def delete_blockers(asset_id: str) -> list[str]:
    """删除前的引用阻断清单；空列表表示可以删。"""
    info = inspect(asset_id)
    if info.get("status") != "PASS":
        return [str(info.get("message") or "资产不存在")]
    kind = info.get("kind")
    aff = info.get("affected") or {}
    blockers: list[str] = []
    if kind == "expert":
        for seat in aff.get("staffing") or []:
            blockers.append(f"在岗卡「{seat}」")
        for pos in aff.get("positions") or []:
            blockers.append(f"岗位卡「{pos}」")
        for sop in aff.get("sops") or []:
            blockers.append(f"SOP「{sop}」")
        for other in aff.get("assets") or []:
            blockers.append(f"被资产「{other}」引用")
        for dept in aff.get("departments") or []:
            blockers.append(f"部门「{dept}」固定部长")
    else:
        for other in aff.get("assets") or []:
            blockers.append(f"被「{other}」引用")
        for project in aff.get("projects") or []:
            blockers.append(f"被项目「{project}」引用")
    return list(dict.fromkeys(blockers))


def validate_used_by(asset_id: str, used_by: list[str]) -> list[str]:
    """used_by 里每一项必须是已登记的专家或已登记的项目；返回不存在的项。"""
    experts = registered_expert_ids()
    projects = project_ids()
    return [item for item in used_by if item not in experts and item not in projects]


def missing_asset_files() -> list[dict[str, str]]:
    """注册表里登记了但磁盘不存在的路径。只读检查，供保存前后与自检使用。"""
    out: list[dict[str, str]] = []
    for entry in registry_entries():
        rel = str(entry.get("path") or "")
        if rel and not (REPO_ROOT / rel).exists():
            out.append({"id": str(entry.get("id") or ""), "path": rel})
    return out
