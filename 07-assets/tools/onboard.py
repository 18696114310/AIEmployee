"""onboard 自检：注册表与磁盘双向核对，报告幽灵条目与岗位漂移。

五类老资产是"目录 + 固定文件名"，岗位卡是单文件，所以岗位单独扫一遍。
岗位核对比资产核对更较真：位子开给一个不存在的专家、一个没发工牌的项目，
比没开还糟——调用方会拿到 401/403，还以为是权限配错了。

编制核对补的是另一半：前五类资产只回答"这个东西存不存在"，
不回答"这个项目的人是不是这个项目的人"。两者混起来就会出现
声明是空的、卡是满的，或者别的项目的专家坐在本项目的部长位上，
而自检照样 PASS。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

TOOL_DIR = Path(__file__).resolve().parent
ASSETS_DIR = TOOL_DIR.parent
REPO_ROOT = ASSETS_DIR.parent
REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
POSITIONS_DIR = ASSETS_DIR / "positions"
PROVISION_PATH = REPO_ROOT / "provision.yaml"
GOVERNANCE_DIR = ASSETS_DIR / "services" / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))
import departments as department_defs  # noqa: E402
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


def _load_yaml(path: Path) -> dict[str, Any]:
    """读不到或不是映射就当空表，不让自检因为一张坏卡整体挂掉。"""
    if not path.exists():
        return {}
    try:
        spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return {}
    return spec if isinstance(spec, dict) else {}


def _provision() -> dict[str, Any]:
    return _load_yaml(PROVISION_PATH)


def _funded_projects() -> set[str]:
    """provision.yaml 里真正发得出工牌的项目。

    工牌发给调用方（requester），项目挂在 requester 的 allowed_projects 上，
    两者不是一回事：以前只认 requester id，于是任何"替项目发起调用"的中间方
    （gzh-studio → comics-studio）开出来的岗位卡都会被误报成没发牌。
    """
    funded: set[str] = set()
    for item in _provision().get("requesters", []) or []:
        if item.get("id"):
            funded.add(str(item["id"]))
        funded.update(str(p) for p in (item.get("allowed_projects") or []) if p)
    return funded


def _front_matter(path: Path) -> dict[str, Any]:
    """expert.md 的头部 front matter。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        spec = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}
    return spec if isinstance(spec, dict) else {}


def _cards(project: str) -> list[dict[str, Any]]:
    folder = REPO_ROOT / "08-staffing" / project
    if not folder.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.yaml")):
        spec = _load_yaml(path)
        if not spec:
            continue
        spec.setdefault("dept", path.stem)
        out.append(spec)
    return out


def _members(card: dict[str, Any]) -> list[tuple[str, str]]:
    """一张在岗卡上的人：(名字, 部长/专家)。部长也算编制成员。"""
    out: list[tuple[str, str]] = []
    minister = str(card.get("minister") or "").strip()
    if minister:
        out.append((minister, "minister"))
    for expert in card.get("experts") or []:
        name = str(expert).strip()
        if name:
            out.append((name, "expert"))
    return out


def _position_cards() -> list[dict[str, Any]]:
    if not POSITIONS_DIR.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(POSITIONS_DIR.glob("*.yaml")):
        spec = _load_yaml(path)
        if spec:
            spec.setdefault("id", path.stem)
            out.append(spec)
    return out


def _staffing_issues() -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    """编制核对，返回 (阻断项, 提醒项, 豁免说明)。

    阻断标准只有一条：这件事会让调用必然失败，或者让结论落不到人身上。
    其余一律降为提醒——自检的价值是让人看见，不是把所有瑕疵都变成红灯。
    """
    errors: list[dict[str, str]] = []
    warns: list[dict[str, str]] = []
    notes: list[dict[str, str]] = []

    projects_dir = REPO_ROOT / "10-projects"
    if not projects_dir.exists():
        return errors, warns, notes

    served: dict[str, list[dict[str, Any]]] = {}
    for entry in _provision().get("requesters", []) or []:
        for project in entry.get("allowed_projects") or []:
            served.setdefault(str(project), []).append(entry)

    def add(bucket: list[dict[str, str]], kind: str, project: str, issue: str, who: str = "") -> None:
        item = {"kind": kind, "id": who or project, "path": f"10-projects/{project}", "issue": issue}
        bucket.append(item)

    for folder in sorted(p for p in projects_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        project = folder.name
        service = _load_yaml(folder / "service.yaml")
        cards = _cards(project)
        declared = {str(d).strip() for d in (service.get("departments") or []) if str(d).strip()}

        # 1 在岗卡挂在没声明的部门上：声明层写 []，运行层有 5 个部门，读声明的人就被骗了。
        for dept in sorted({str(c.get("dept") or "").strip() for c in cards} - declared):
            if not dept:
                continue
            add(errors, "department_undeclared", project, f"{dept} 有在岗卡，但 service.yaml 没声明这个部门", dept)

        # 2 以前的 spec.yaml 也写部门与部长，与在岗卡各说各话；那份已删除，
        #   部长与专家只在 08-staffing/<project>/<dept>.yaml 一处定义。留下的是提醒：
        #   谁再把 spec.yaml 加回来，就说明又出现了第二份编制。
        if (folder / "spec.yaml").exists():
            add(
                warns,
                "declaration_duplicated",
                project,
                "spec.yaml 与 08-staffing 重复声明编制，删掉它——编制只认在岗卡",
            )

        # 3 声明了部门却没有在岗卡：空部门合法（还没招人），只提醒。
        for dept in sorted(declared - {str(c.get("dept") or "").strip() for c in cards}):
            add(warns, "department_empty", project, f"{dept} 已声明但还没有在岗卡", dept)

        # 3.5 部长与部门对不上：部门固定部长是公司级常设岗（departments.yaml），
        #     在岗卡写成别人时，页面上就是这个人坐部长位，而且不会被任何校验拦住。
        for card in cards:
            dept = str(card.get("dept") or "").strip()
            fixed = department_defs.default_minister(dept)
            current = str(card.get("minister") or "").strip()
            if fixed and current and current != fixed:
                add(
                    warns,
                    "roster_minister_mismatch",
                    project,
                    f"{dept} 的部长是 {current}，该部门固定部长是 {fixed}，页面上会对不上部门",
                    dept,
                )


        roster = {name for card in cards for name, _ in _members(card)}
        # 一个项目可以有多个调用方，各自发牌范围不同；编制成员只要有一个调用方能调到他，
        # 就不算死位。全都调不到才是错——人坐在那里，牌没发出去。
        allowed_union: set[str] = set()
        for entry in served.get(project, []):
            allowed_union.update(str(x).strip() for x in (entry.get("allowed_experts") or []))

        # 4 编制里的每个人：卡在不在、还是不是 active、是不是本项目的。
        for card in cards:
            dept = str(card.get("dept") or "")
            for name, role in _members(card):
                card_path = REPO_ROOT / "06-experts" / name / "expert.md"
                if not card_path.exists():
                    add(errors, "roster_unknown_expert", project, f"{dept} 的{role} {name} 没有专家卡", name)
                    continue
                meta = _front_matter(card_path)
                status = str(meta.get("status") or "active").strip()
                used_by = {str(x).strip() for x in (meta.get("used_by") or []) if str(x).strip()}
                if status != "active":
                    add(warns, "roster_inactive_expert", project, f"{dept} 的{role} {name} 状态是 {status}，能调但内容不可用", name)
                # 部门固定部长是公司级常设岗：跨项目任同一部门部长不算借人。
                fixed_seat = role == "minister" and name == department_defs.default_minister(dept)
                if not fixed_seat and used_by and project not in used_by:
                    # 归属白纸黑字写着别的项目，就是借人：约定是每个项目的人各自独立。
                    add(
                        errors,
                        "roster_borrowed_expert",
                        project,
                        f"{dept} 的{role} {name} 归属 {'/'.join(sorted(used_by))}，不属于 {project}",
                        name,
                    )
                elif not fixed_seat and not used_by:
                    add(warns, "roster_unclaimed_expert", project, f"{dept} 的{role} {name} 未登记归属（used_by 为空）", name)
                # 专家的牌要在本项目的某个调用方手里，否则一调就是 403 EXPERT_NOT_ALLOWED。
                if role == "expert" and allowed_union and name not in allowed_union:
                    add(
                        errors,
                        "roster_unfunded_expert",
                        project,
                        f"{name} 坐在 {dept}，但本项目没有任何调用方给他发牌，坐上去也调不动",
                        name,
                    )

        # 5 岗位卡指的人必须在编制里：位子开给不在编的人，等于开给空气。
        for position in _position_cards():
            if str(position.get("project") or "") != project:
                continue
            expert = str(position.get("expert") or "").strip()
            if roster and expert and expert not in roster:
                add(
                    errors,
                    "position_expert_unseated",
                    project,
                    f"岗位 {position.get('id')} 派给 {expert}，但 {expert} 不在 {project} 的编制里",
                    str(position.get("id") or ""),
                )

        # 组织信号：只提醒，不拦。这两条不是数据写错，是"每个部门都得有人当部长"
        # 这类填表习惯留下的痕迹——唯一的员工被提成部长，于是没人做事、全员皆官。
        ministers = [n for c in cards for n, role in _members(c) if role == "minister"]
        workers = [n for c in cards for n, role in _members(c) if role == "expert"]
        if workers and len(ministers) >= len(workers):
            add(
                warns,
                "org_top_heavy",
                project,
                f"{len(ministers)} 个部长、{len(workers)} 个专家：管人的不比做事的人少，看一眼是不是硬凑的",
            )
        for card in cards:
            dept = str(card.get("dept") or "")
            if not str(card.get("minister") or "").strip():
                continue
            if [n for n, role in _members(card) if role == "expert"]:
                continue
            add(warns, "department_minister_only", project, f"{dept} 只有部长，没有做事的专家", dept)

    # 6 分配做完了却不开校验开关：人坐在位上，调用仍可绕开岗位卡，分配等于白做。
    for entry in _provision().get("requesters", []) or []:
        if entry.get("require_position"):
            continue
        requester = str(entry.get("id") or "")
        projects = [str(p) for p in (entry.get("allowed_projects") or []) if p]
        staffed = [p for p in projects if _cards(p)]
        seated = [p for p in projects if any(str(c.get("project") or "") == p for c in _position_cards())]
        if not (staffed and seated):
            continue
        if str(entry.get("position_gap") or "").strip():
            notes.append(
                {
                    "kind": "position_gap_declared",
                    "id": requester,
                    "path": "provision.yaml",
                    "issue": f"承诺不开岗位校验，理由：{entry.get('position_gap')}",
                }
            )
            continue
        errors.append(
            {
                "kind": "position_switch_off",
                "id": requester,
                "path": "provision.yaml",
                "issue": f"{'/'.join(staffed)} 已有在岗卡与岗位卡，require_position 却是 false：不带岗位的调用照样放行",
            }
        )
    return errors, warns, notes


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


def _sop_issues(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    """SOP 步骤表引用的专家必须存在；SOP 归属项目时，专家必须在该项目在岗。"""
    issues: list[dict[str, str]] = []
    projects = {p.parent.name for p in (REPO_ROOT / "10-projects").glob("*/service.yaml")}
    for entry in entries:
        if entry.get("kind") != "sop":
            continue
        rel = str(entry.get("path") or "")
        body = REPO_ROOT / rel / "SOP.md"
        if not rel or not body.exists():
            continue
        people_by_project: dict[str, set[str]] = {}
        for project in entry.get("used_by") or []:
            if str(project) not in projects:
                continue
            people: set[str] = set()
            folder = REPO_ROOT / "08-staffing" / str(project)
            if folder.exists():
                for card in folder.glob("*.yaml"):
                    spec = yaml.safe_load(card.read_text(encoding="utf-8")) or {}
                    if spec.get("minister"):
                        people.add(str(spec["minister"]).strip())
                    people.update(str(x).strip() for x in (spec.get("experts") or []))
            people_by_project[str(project)] = people
        for line in body.read_text(encoding="utf-8").splitlines():
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 4 or not cells[0].isdigit():
                continue
            expert = cells[1]
            if not (REPO_ROOT / "06-experts" / expert / "expert.md").exists():
                issues.append(
                    {
                        "kind": "sop_unknown_expert",
                        "id": str(entry.get("id") or ""),
                        "path": f"{rel}/SOP.md",
                        "issue": f"第 {cells[0]} 步引用的专家卡不存在：06-experts/{expert}/expert.md",
                    }
                )
                continue
            for project, people in people_by_project.items():
                if people and expert not in people:
                    issues.append(
                        {
                            "kind": "sop_unseated_expert",
                            "id": str(entry.get("id") or ""),
                            "path": f"{rel}/SOP.md",
                            "issue": f"第 {cells[0]} 步的专家 {expert} 不在项目 {project} 的编制里",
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
    sop_issues = _sop_issues(entries)
    staffing_errors, staffing_warns, exemptions = _staffing_issues()
    return {
        "status": "FAIL" if ghosts or issues or provision_issues or sop_issues or staffing_errors else "PASS",
        "ghosts": ghosts,
        "position_issues": issues,
        "provision_issues": provision_issues,
        "sop_issues": sop_issues,
        # 会被调用打到脸上的问题：部门没声明、借人、位上没人。
        "staffing_issues": staffing_errors,
        # 不会立刻失败但会烂掉的问题：退役专家、空部门、归属未登记。
        "warnings": staffing_warns,
        # 有书面理由的豁免，列出来让人每年看一眼还成不成立。
        "exemptions": exemptions,
        "checked": len(entries),
    }


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
