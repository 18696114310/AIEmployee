"""asset-add 三件套。机器起草编号与草稿，Owner 点头后才 deploy。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import yaml

TOOL_DIR = Path(__file__).resolve().parent
# 工具位于 07-assets/tools/asset-add/，往上两级才是 07-assets。
ASSETS_DIR = TOOL_DIR.parents[1]
REPO_ROOT = TOOL_DIR.parents[2]
SERVICES_DIR = ASSETS_DIR / "services"
GOVERNANCE_DIR = SERVICES_DIR / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))
from write_channel import write_guarded  # noqa: E402

REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
TEMPLATES_DIR = REPO_ROOT / "04-templates"

KIND_DIRS = {
    "expert": "06-experts",
    "skill": "07-assets/skills",
    "memory": "07-assets/memory",
    "sop": "07-assets/sop",
    "tool": "07-assets/tools",
    # 岗位卡是单文件不是目录：一个环节一张卡，按 id 引用，不做多版本快照。
    "position": "07-assets/positions",
}
FILENAMES = {
    "expert": "expert.md",
    "skill": "SKILL.md",
    "memory": "MEMORY.md",
    "sop": "SOP.md",
    "tool": "TOOL.md",
    "position": "{id}.yaml",
}


def _registry() -> dict[str, Any]:
    return yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {"version": 1, "assets": []}


def _asset_id(kind: str, name: str) -> str:
    base = name.strip().lower().replace(" ", "-")
    # 专家与岗位按 id 引用、不并存旧版本，所以不带版本后缀。
    return base if kind in ("expert", "position") else f"{base}@1.0.0"


def _paths(kind: str, asset_id: str) -> tuple[str, str]:
    """返回 (注册表 path, 文件相对路径)。

    五类老资产是"目录 + 固定文件名"，注册表记目录；岗位卡是单文件，
    注册表直接记文件，这样 onboard 的存在性校验一行逻辑就能覆盖两种。
    """
    base = KIND_DIRS[kind]
    if kind == "position":
        rel = f"{base}/{asset_id}.yaml"
        return rel, rel
    directory = f"{base}/{asset_id}"
    return directory, f"{directory}/{FILENAMES[kind]}"


def validate(
    kind: str, name: str, scope: list[str] | None = None, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """算 id、查重、复制模板、生成草稿。不落盘。

    extra 用来填模板里的 {{project}} / {{expert}} / {{stage}} 这类占位；
    没填的占位原样留给 Owner，机器不猜。
    """
    if kind not in KIND_DIRS:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"未知类型 {kind}"}
    asset_id = _asset_id(kind, name)
    registry = _registry()
    if any(a.get("id") == asset_id for a in registry.get("assets", [])):
        return {"status": "FAIL", "code": "ASSET_EXISTS", "message": asset_id}
    registry_rel, file_rel = _paths(kind, asset_id)
    if (REPO_ROOT / registry_rel).exists():
        return {"status": "FAIL", "code": "ASSET_EXISTS", "message": registry_rel}
    template = TEMPLATES_DIR / f"{kind}.md"
    if not template.exists():
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"缺模板 {template}"}

    values: dict[str, Any] = {"id": asset_id, "name": name, "scope": json.dumps(scope or [])}
    values.update({k: v for k, v in (extra or {}).items() if v is not None})
    body = template.read_text(encoding="utf-8")
    for key, value in values.items():
        body = body.replace("{{" + str(key) + "}}", str(value))

    entry: dict[str, Any] = {
        "id": asset_id,
        "name": str(values.get("name") or name),
        "kind": kind,
        "version": "1.0.0",
        "path": registry_rel,
        "used_by": [],
        "always_on": False,
        "verified_at": date.today().isoformat(),
    }
    if kind == "memory":
        entry["scope"] = scope or []
    if kind == "position":
        # 岗位的 used_by 是"谁占这个位子"，与资产的"挂在谁名下"同源，便于反查。
        entry["used_by"] = [str(values["expert"])] if values.get("expert") else []
        entry["project"] = str(values.get("project") or "")
        entry["stage"] = str(values.get("stage") or "")
    plan = {
        "id": asset_id,
        "kind": kind,
        "target": str(REPO_ROOT / file_rel),
        "content": body,
        "registry_entry": entry,
    }
    return {"status": "PASS", "plan": plan, "id": asset_id}


def simulate(asset_id: str) -> dict[str, Any]:
    """反查 used_by 与在岗卡，列影响面。不落盘。"""
    registry = _registry()
    entry = next((a for a in registry.get("assets", []) if a.get("id") == asset_id), None)
    if entry is None:
        return {"status": "FAIL", "code": "ASSET_NOT_FOUND", "message": asset_id}

    if entry.get("kind") == "position":
        # 岗位的影响面写在卡里，不用猜：占位专家 + 所属项目。
        project = str(entry.get("project") or "")
        return {
            "status": "PASS",
            "id": asset_id,
            "affected_experts": sorted({str(x) for x in (entry.get("used_by") or []) if x}),
            "affected_projects": [project] if project else [],
        }

    affected_experts = list(entry.get("used_by") or [])
    affected_projects: list[str] = []
    staffing_root = REPO_ROOT / "08-staffing"
    if staffing_root.exists():
        for card in staffing_root.rglob("*.yaml"):
            text = card.read_text(encoding="utf-8")
            if asset_id in text:
                affected_experts.append(card.stem)
                affected_projects.append(card.parent.name)
    return {
        "status": "PASS",
        "id": asset_id,
        "affected_experts": sorted(set(affected_experts)),
        "affected_projects": sorted(set(affected_projects)),
    }


def deploy_plan(plan: dict[str, Any], authorization: str = "") -> dict[str, Any]:
    """按计划字典写目录、正文、注册表；高风险，必须带授权编号。"""
    target = plan["target"]
    receipt = write_guarded(
        {
            "target": target,
            "payload": plan["content"],
            "risk": "high",
            "requester": "asset-add",
            "authorization": authorization,
        }
    )
    if receipt["status"] != "committed":
        return {"status": receipt["status"], "op": receipt}

    registry = _registry()
    entry = plan["registry_entry"]
    if not any(a.get("id") == entry["id"] for a in registry.get("assets", [])):
        registry.setdefault("assets", []).append(entry)
    registry_receipt = write_guarded(
        {
            "target": str(REGISTRY_PATH),
            "payload": yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
            "risk": "high",
            "requester": "asset-add",
            "authorization": authorization,
        }
    )
    return {"status": "deployed", "id": entry["id"], "receipt": receipt, "registry": registry_receipt}


def deploy(plan_path: str, authorization: str = "") -> dict[str, Any]:
    """CLI 入口：读计划文件后交给 deploy_plan。"""
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    return deploy_plan(plan, authorization)


def main() -> None:
    parser = argparse.ArgumentParser(prog="asset-add")
    sub = parser.add_subparsers(dest="command", required=True)
    p_validate = sub.add_parser("validate")
    p_validate.add_argument("--kind", required=True)
    p_validate.add_argument("--name", required=True)
    p_validate.add_argument("--scope", nargs="*", default=[])
    # 模板里的占位由 Owner 用 --field 填，机器不猜 project / expert / stage。
    p_validate.add_argument("--field", action="append", default=[], metavar="KEY=VALUE")
    p_simulate = sub.add_parser("simulate")
    p_simulate.add_argument("--id", required=True)
    p_deploy = sub.add_parser("deploy")
    p_deploy.add_argument("--plan", required=True)
    p_deploy.add_argument("--authorization", default="")
    args = parser.parse_args()
    if args.command == "validate":
        extra: dict[str, str] = {}
        for item in args.field:
            if "=" not in item:
                result = {
                    "status": "FAIL",
                    "code": "VALIDATION_FAILED",
                    "message": f"--field 要写成 KEY=VALUE，收到 {item}",
                }
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return
            key, value = item.split("=", 1)
            extra[key.strip()] = value.strip()
        result = validate(args.kind, args.name, args.scope, extra)
    elif args.command == "simulate":
        result = simulate(args.id)
    else:
        result = deploy(args.plan, args.authorization)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
