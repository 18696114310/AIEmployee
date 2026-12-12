"""onboard 自检：注册表与磁盘双向核对，报告幽灵条目与岗位漂移。

五类老资产是"目录 + 固定文件名"，岗位卡是单文件，所以岗位单独扫一遍。
岗位核对比资产核对更较真：位子开给一个不存在的专家、一个没发工牌的项目，
比没开还糟——调用方会拿到 401/403，还以为是权限配错了。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

TOOL_DIR = Path(__file__).resolve().parent
ASSETS_DIR = TOOL_DIR.parent
REPO_ROOT = ASSETS_DIR.parent
REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
POSITIONS_DIR = ASSETS_DIR / "positions"
PROVISION_PATH = REPO_ROOT / "provision.yaml"
SCAN_DIRS = {
    "expert": (REPO_ROOT / "06-experts", "expert.md"),
    "skill": (REPO_ROOT / "07-assets" / "skills", "SKILL.md"),
    "memory": (REPO_ROOT / "07-assets" / "memory", "MEMORY.md"),
    "sop": (REPO_ROOT / "07-assets" / "sop", "SOP.md"),
    "tool": (REPO_ROOT / "07-assets" / "tools", "TOOL.md"),
}

AUTHORITIES = ("read", "suggest", "draft", "act")
DEGRADES = ("escalate", "pass", "block")
POSITION_REQUIRED = ("id", "name", "project", "stage", "expert")


def _funded_projects() -> set[str]:
    """provision.yaml 里发过工牌的项目。文件不在就跳过这项检查，不凭空报错。"""
    if not PROVISION_PATH.exists():
        return set()
    spec = yaml.safe_load(PROVISION_PATH.read_text(encoding="utf-8")) or {}
    return {str(item.get("id")) for item in spec.get("requesters", []) if item.get("id")}


def _position_issues(registered: dict[str, str]) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if not POSITIONS_DIR.exists():
        return issues
    funded = _funded_projects()

    for path in sorted(POSITIONS_DIR.glob("*.yaml")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        try:
            card = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            issues.append(
                {"kind": "position_unparsable", "id": path.stem, "path": relative, "issue": str(exc)}
            )
            continue
        position_id = str(card.get("id") or path.stem)

        def add(kind: str, issue: str, pid: str = position_id) -> None:
            issues.append({"kind": kind, "id": pid, "path": relative, "issue": issue})

        if relative not in registered:
            add("position_unregistered", "岗位卡未登记注册表，资产页与自检都看不见它")
        if position_id != path.stem:
            add("position_id_mismatch", f"id 与文件名不一致：{position_id} vs {path.stem}")
        for name in POSITION_REQUIRED:
            if not str(card.get(name) or "").strip():
                add("position_incomplete", f"缺字段 {name}")

        authority = str(card.get("authority") or "")
        if authority and authority not in AUTHORITIES:
            add("position_bad_authority", f"authority 只能取 {'/'.join(AUTHORITIES)}，现在是 {authority}")
        degrade = str(card.get("degrade") or "")
        if degrade and degrade not in DEGRADES:
            add("position_bad_degrade", f"degrade 只能取 {'/'.join(DEGRADES)}，现在是 {degrade}")

        expert = str(card.get("expert") or "")
        if expert and not (REPO_ROOT / "06-experts" / expert / "expert.md").exists():
            add("position_unknown_expert", f"专家卡不存在：06-experts/{expert}/expert.md")
        project = str(card.get("project") or "")
        if project and not (REPO_ROOT / "10-projects" / project).exists():
            add("position_unknown_project", f"项目卡不存在：10-projects/{project}")
        if project and funded and project not in funded:
            add("position_unfunded", f"项目 {project} 未在 provision.yaml 发工牌，调用会被 401")
    return issues


def _provision_issues() -> list[dict[str, str]]:
    """发牌与编制对一遍。

    牌发给一个不在编制里的人，等于给他一个空位子：调用能进来，
    但结论落不到任何部门头上，出了问题也找不到人。
    """
    issues: list[dict[str, str]] = []
    if not PROVISION_PATH.exists():
        return issues
    spec = yaml.safe_load(PROVISION_PATH.read_text(encoding="utf-8")) or {}
    for entry in spec.get("requesters", []):
        requester = str(entry.get("id") or "")
        if not requester:
            continue
        for expert in entry.get("allowed_experts") or []:
            name = str(expert).strip()
            if not name:
                continue
            card = REPO_ROOT / "06-experts" / name / "expert.md"
            if not card.exists():
                issues.append(
                    {
                        "kind": "provision_unknown_expert",
                        "id": requester,
                        "path": "provision.yaml",
                        "issue": f"发牌的专家不存在：06-experts/{name}/expert.md",
                    }
                )
                continue
            people: set[str] = set()
            for project in entry.get("allowed_projects") or []:
                folder = REPO_ROOT / "08-staffing" / str(project)
                if not folder.exists():
                    continue
                for path in folder.glob("*.yaml"):
                    card_spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                    if card_spec.get("minister"):
                        people.add(str(card_spec["minister"]).strip())
                    people.update(str(x).strip() for x in (card_spec.get("experts") or []))
            if people and name not in people:
                issues.append(
                    {
                        "kind": "provision_unseated",
                        "id": requester,
                        "path": "provision.yaml",
                        "issue": f"{name} 拿到了牌，但不在任何一个授权项目的编制里",
                    }
                )
    return issues


def check() -> dict[str, Any]:
    registry = yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {}
    entries = registry.get("assets", [])
    registered = {a.get("path"): a.get("id") for a in entries}
    ghosts: list[dict[str, str]] = []

    for relative, asset_id in registered.items():
        if relative and not (REPO_ROOT / relative).exists():
            ghosts.append({"kind": "registry_only", "id": asset_id, "path": relative})

    for root, marker in SCAN_DIRS.values():
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or not (child / marker).exists():
                continue
            relative = child.relative_to(REPO_ROOT).as_posix()
            if relative not in registered:
                ghosts.append({"kind": "disk_only", "id": child.name, "path": relative})

    issues = _position_issues(registered)
    provision_issues = _provision_issues()
    return {
        "status": "FAIL" if ghosts or issues or provision_issues else "PASS",
        "ghosts": ghosts,
        "position_issues": issues,
        "provision_issues": provision_issues,
        "checked": len(entries),
    }


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
