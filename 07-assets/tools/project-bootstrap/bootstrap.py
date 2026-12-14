"""project-bootstrap：把一份声明变成项目卡与在岗卡草稿，授权后才写盘。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

TOOL_DIR = Path(__file__).resolve().parent
# 工具位于 07-assets/tools/project-bootstrap/，往上两级才是 07-assets。
ASSETS_DIR = TOOL_DIR.parents[1]
REPO_ROOT = TOOL_DIR.parents[2]
GOVERNANCE_DIR = ASSETS_DIR / "services" / "governance"
PROJECT_SERVICE_DIR = ASSETS_DIR / "services" / "project-service"
for extra in (GOVERNANCE_DIR, PROJECT_SERVICE_DIR):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
from write_channel import write_guarded  # noqa: E402
from service import registerProject  # noqa: E402
import departments as department_defs  # noqa: E402

# 部门清单不再在这里写死：`07-assets/registry/departments.yaml` 是唯一真源。
DEPARTMENTS = department_defs.ids()


def _registry() -> dict[str, Any]:
    return yaml.safe_load((ASSETS_DIR / "registry" / "registry.yaml").read_text(encoding="utf-8")) or {}


def _interfaces() -> dict[str, Any]:
    return yaml.safe_load((REPO_ROOT / "interfaces.yaml").read_text(encoding="utf-8")) or {}


def bootstrap_spec(
    spec: dict[str, Any],
    apply: bool = False,
    authorization: str = "",
    create_dir: bool = False,
) -> dict[str, Any]:
    """直接吃声明字典。create_dir 允许新项目首次落盘（父目录由写通道自动建）。"""
    project = str(spec.get("project", "")).strip()
    if not project or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project):
        return {"status": "FAIL", "code": "PROJECT_ID_MISMATCH", "message": "project 只能是小写字母、数字与连字符"}

    registry_ids = {a.get("id") for a in _registry().get("assets", [])}
    interface_ids = {i.get("id") for i in _interfaces().get("interfaces", [])}

    def owner(expert: str) -> list[str]:
        """专家卡上的 used_by。空表示还没归属，谁都可以接。"""
        text = (REPO_ROOT / "06-experts" / expert / "expert.md").read_text(encoding="utf-8")
        if not text.startswith("---"):
            return []
        parts = text.split("---", 2)
        if len(parts) < 3:
            return []
        front = yaml.safe_load(parts[1]) or {}
        return [str(x).strip() for x in (front.get("used_by") or []) if str(x).strip()]

    for dept in spec.get("departments", []):
        minister = dept.get("minister", "")
        experts = dept.get("experts") or []
        fixed_minister = department_defs.default_minister(str(dept.get("id") or ""))
        for expert, role in [(minister, "minister"), *((e, "expert") for e in experts)]:
            if not expert:
                continue
            card = REPO_ROOT / "06-experts" / expert / "expert.md"
            if expert not in registry_ids or not card.exists():
                return {"status": "FAIL", "code": "EXPERT_CARD_MISSING", "message": expert}
            # 归属写着别的项目就是借人：他不在本项目的发牌名单里，接进来也调不动。
            # 例外：部门固定部长是公司级常设岗，允许跨项目担任同一部门部长；
            # 专家席不豁免，仍按项目归属校验。
            borrowed = owner(expert)
            exempt = role == "minister" and bool(fixed_minister) and expert == fixed_minister
            if borrowed and project not in borrowed and not exempt:
                return {
                    "status": "FAIL",
                    "code": "EXPERT_BORROWED",
                    "message": f"{expert} 归属 {'/'.join(borrowed)}，不属于 {project}",
                }
        if minister in experts or len(experts) != len(set(experts)):
            return {"status": "FAIL", "code": "SEAT_CONFLICT", "message": dept.get("id", "")}
    for channel in spec.get("channels", []):
        if channel not in interface_ids:
            return {"status": "FAIL", "code": "CHANNEL_NOT_REGISTERED", "message": channel}

    project_dir = REPO_ROOT / "10-projects" / project
    if not project_dir.is_dir() and not create_dir:
        return {"status": "FAIL", "code": "PROJECT_ID_MISMATCH", "message": str(project_dir)}
    if apply and project_dir.exists() and (project_dir / "service.yaml").exists():
        existing = yaml.safe_load((project_dir / "service.yaml").read_text(encoding="utf-8")) or {}
        if existing.get("status") == "closed":
            return {"status": "FAIL", "code": "PROJECT_CLOSED", "message": project}

    drafts: list[dict[str, str]] = [
        {
            "target": str(project_dir / "service.yaml"),
            "payload": yaml.safe_dump(
                {
                    "id": project,
                    "name": spec.get("name", project),
                    "departments": [d.get("id") for d in spec.get("departments", [])],
                    "channels": spec.get("channels", []),
                    "status": "active",
                },
                allow_unicode=True,
                sort_keys=False,
            ),
        }
    ]
    for dept in spec.get("departments", []):
        experts = dept.get("experts") or []
        minister = dept.get("minister", "")
        # 部长随部门默认接入：只有部长、没有专家也要建卡，否则新建项目的部长落不了盘。
        if not experts and not minister:
            continue
        drafts.append(
            {
                "target": str(REPO_ROOT / "08-staffing" / project / f"{dept['id']}.yaml"),
                "payload": yaml.safe_dump(
                    {
                        "project": project,
                        "dept": dept["id"],
                        "minister": minister,
                        "experts": experts,
                        "status": "active",
                    },
                    allow_unicode=True,
                    sort_keys=False,
                ),
            }
        )

    plan = {"project": project, "drafts": drafts, "departments": DEPARTMENTS}
    if not apply:
        return {"status": "DRAFT", "plan": plan}
    if not authorization:
        return {"status": "UNAUTHORIZED", "plan": plan}

    receipts = []
    for draft in drafts:
        receipts.append(
            write_guarded(
                {
                    "target": draft["target"],
                    "payload": draft["payload"],
                    "risk": "high",
                    "requester": "project-bootstrap",
                    "authorization": authorization,
                }
            )
        )
    if any(r["status"] != "committed" for r in receipts):
        return {"status": "WRITE_FAILED", "receipts": receipts}
    registered = registerProject(
        {
            "id": project,
            "name": spec.get("name", project),
            "departments": [d.get("id") for d in spec.get("departments", [])],
            "channels": spec.get("channels", []),
            "status": "active",
        }
    )
    return {"status": "applied", "project": project, "registered": registered, "receipts": receipts}


def bootstrap(spec_path: str, apply: bool = False, authorization: str = "") -> dict[str, Any]:
    """CLI 入口：读声明文件后交给 bootstrap_spec。"""
    spec = yaml.safe_load(Path(spec_path).read_text(encoding="utf-8")) or {}
    return bootstrap_spec(spec, apply=apply, authorization=authorization)


def main() -> None:
    parser = argparse.ArgumentParser(prog="project-bootstrap")
    parser.add_argument("--spec", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--authorization", default="")
    args = parser.parse_args()
    result = bootstrap(args.spec, apply=args.apply, authorization=args.authorization)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
