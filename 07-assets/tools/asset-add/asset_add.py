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
}
FILENAMES = {
    "expert": "expert.md",
    "skill": "SKILL.md",
    "memory": "MEMORY.md",
    "sop": "SOP.md",
    "tool": "TOOL.md",
}


def _registry() -> dict[str, Any]:
    return yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {"version": 1, "assets": []}


def _asset_id(kind: str, name: str) -> str:
    base = name.strip().lower().replace(" ", "-")
    return base if kind == "expert" else f"{base}@1.0.0"


def validate(kind: str, name: str, scope: list[str] | None = None) -> dict[str, Any]:
    """算 id、查重、复制模板、生成草稿。不落盘。"""
    if kind not in KIND_DIRS:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"未知类型 {kind}"}
    asset_id = _asset_id(kind, name)
    registry = _registry()
    if any(a.get("id") == asset_id for a in registry.get("assets", [])):
        return {"status": "FAIL", "code": "ASSET_EXISTS", "message": asset_id}
    relative = f"{KIND_DIRS[kind]}/{asset_id}"
    if (REPO_ROOT / relative).exists():
        return {"status": "FAIL", "code": "ASSET_EXISTS", "message": relative}
    template = TEMPLATES_DIR / f"{kind}.md"
    if not template.exists():
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"缺模板 {template}"}

    body = (
        template.read_text(encoding="utf-8")
        .replace("{{id}}", asset_id)
        .replace("{{name}}", name)
        .replace("{{scope}}", json.dumps(scope or []))
    )
    entry = {
        "id": asset_id,
        "kind": kind,
        "version": "1.0.0",
        "path": relative,
        "used_by": [],
        "always_on": False,
        "verified_at": date.today().isoformat(),
    }
    if kind == "memory":
        entry["scope"] = scope or []
    plan = {
        "id": asset_id,
        "kind": kind,
        "target": str(REPO_ROOT / relative / FILENAMES[kind]),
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
    p_simulate = sub.add_parser("simulate")
    p_simulate.add_argument("--id", required=True)
    p_deploy = sub.add_parser("deploy")
    p_deploy.add_argument("--plan", required=True)
    p_deploy.add_argument("--authorization", default="")
    args = parser.parse_args()
    if args.command == "validate":
        result = validate(args.kind, args.name, args.scope)
    elif args.command == "simulate":
        result = simulate(args.id)
    else:
        result = deploy(args.plan, args.authorization)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
