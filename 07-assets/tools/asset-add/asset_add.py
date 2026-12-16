"""asset-add 三件套。机器起草编号与草稿，Owner 点头后才 deploy。"""
from __future__ import annotations

import argparse
import json
import re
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
for _extra in (GOVERNANCE_DIR, TOOL_DIR):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))
from write_channel import delete_guarded, write_guarded  # noqa: E402
from asset_registry import registry_lock  # noqa: E402
import asset_guard  # noqa: E402
from pinyin_id import to_slug, unknown_chars  # noqa: E402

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
# 与 03-naming/schemas.md、web/expert_edit.py 同一套规则。中文名不能当 id，
# 否则目录建得出来，编辑页和 bootstrap 却进不去。
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")


def _registry() -> dict[str, Any]:
    return yaml.safe_load(REGISTRY_PATH.read_text(encoding="utf-8")) or {"version": 1, "assets": []}


def _asset_id(kind: str, name: str, asset_id: str = "") -> str | None:
    """算 id。显式 id 优先；没给时中文名走拼音转写，英文名沿用旧行为。

    转不出来的生僻字不猜——交给 Owner 手填，避免生成一个对不上名字的机器键。
    """
    candidate = asset_id.strip()
    if not candidate:
        raw = name.strip()
        candidate = (
            to_slug(raw) if any(ord(ch) > 127 for ch in raw) else raw.lower().replace(" ", "-")
        ) or ""
    if not ID_PATTERN.fullmatch(candidate):
        return None
    # 专家与岗位按 id 引用、不并存旧版本，所以不带版本后缀。
    if kind in ("expert", "position") or "@" in candidate:
        return candidate
    return f"{candidate}@1.0.0"


def suggest_id(name: str) -> dict[str, Any]:
    """给前端实时预览用的建议 id，不落盘。"""
    slug = to_slug(name)
    return {
        "status": "PASS" if slug else "FAIL",
        "id": slug or "",
        "unknown": unknown_chars(name),
    }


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
    kind: str,
    name: str,
    scope: list[str] | None = None,
    extra: dict[str, Any] | None = None,
    asset_id: str = "",
) -> dict[str, Any]:
    """算 id、查重、复制模板、生成草稿。不落盘。

    extra 用来填模板里的 {{project}} / {{expert}} / {{stage}} 这类占位；
    没填的占位原样留给 Owner，机器不猜。asset_id 是显式英文 id，
    名称用中文时必填；英文名可以省略，保持老调用方不变。
    """
    if kind not in KIND_DIRS:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"未知类型 {kind}"}
    resolved = _asset_id(kind, name, asset_id)
    if resolved is None:
        unknown = unknown_chars(name)
        message = "英文 id 只能是小写字母、数字与连字符"
        if unknown:
            message = f"这些字没收录拼音，请另填英文 id：{''.join(unknown)}"
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": message}
    asset_id = resolved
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
    card_target = str(REPO_ROOT / file_rel)
    # 专家卡单独生成人格草稿：web 的另一个新建入口本来就是卡 + 人格 + 注册表三件，
    # 资产库这条路径不能只落一半，否则装配时人格为空。
    extra_files: list[dict[str, str]] = []
    if kind == "expert":
        extra_files.append(
            {
                "role": "persona",
                "target": str(REPO_ROOT / KIND_DIRS[kind] / asset_id / "persona.md"),
                "content": "---\nalways_on: false\n---\n\n待补充。\n",
            }
        )
    registry_target = str(REGISTRY_PATH)
    plan = {
        "id": asset_id,
        "kind": kind,
        "target": card_target,
        "content": body,
        "extra_files": extra_files,
        "registry_target": registry_target,
        # 预览用：把真实要写的路径一次列全，避免"部署成功却少一个文件"。
        "files": [card_target] + [f["target"] for f in extra_files] + [registry_target],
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
    """按计划字典写目录、正文、注册表；高风险，必须带授权编号。

    每一处写入都看回执。任何一处失败就如实返回失败状态并带已写入清单，
    不再把"卡写进去了、注册表没跟上"报告成 deployed。
    """
    written: list[str] = []
    ops: list[dict[str, str]] = [{"target": plan["target"], "payload": plan["content"]}]
    ops.extend(
        {"target": f["target"], "payload": f["content"]}
        for f in (plan.get("extra_files") or [])
    )
    first_receipt: dict[str, Any] | None = None
    for op in ops:
        receipt = write_guarded(
            {
                "target": op["target"],
                "payload": op["payload"],
                "risk": "high",
                "requester": "asset-add",
                "authorization": authorization,
            }
        )
        if first_receipt is None:
            first_receipt = receipt
        if receipt["status"] != "committed":
            return {
                "status": receipt["status"],
                "op": receipt,
                "written": written,
                "partial": True,
            }
        written.append(op["target"])

    with registry_lock(registry_path=REGISTRY_PATH):
        registry = _registry()
        entry = plan["registry_entry"]
        if not any(a.get("id") == entry["id"] for a in registry.get("assets", [])):
            registry.setdefault("assets", []).append(entry)
        registry_target = str(plan.get("registry_target") or REGISTRY_PATH)
        registry_receipt = write_guarded(
            {
                "target": registry_target,
                "payload": yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
                "risk": "high",
                "requester": "asset-add",
                "authorization": authorization,
            }
        )
        if registry_receipt["status"] != "committed":
            return {
                "status": registry_receipt["status"],
                "op": registry_receipt,
                "written": written,
                "partial": True,
            }
        written.append(registry_target)
    return {
        "status": "deployed",
        "id": entry["id"],
        "receipt": first_receipt or {},
        "registry": registry_receipt,
        "files": written,
    }


def _delete_blockers(entry: dict[str, Any], registry: dict[str, Any]) -> list[str]:
    """删除前查引用：仍被在岗卡、其他资产或部门固定岗用着的不能删。"""
    asset_id = str(entry.get("id") or "")
    kind = str(entry.get("kind") or "")
    blockers: list[str] = []
    if kind == "expert":
        dept_path = ASSETS_DIR / "registry" / "departments.yaml"
        try:
            depts = yaml.safe_load(dept_path.read_text(encoding="utf-8")) or {}
        except OSError:
            depts = {}
        for item in depts.get("departments") or []:
            if str(item.get("minister") or "") == asset_id:
                blockers.append(f"部门「{item.get('name') or item.get('id')}」固定部长")
        staffing_root = REPO_ROOT / "08-staffing"
        if staffing_root.exists():
            for card in sorted(staffing_root.rglob("*.yaml")):
                try:
                    spec = yaml.safe_load(card.read_text(encoding="utf-8")) or {}
                except (OSError, yaml.YAMLError):
                    continue
                label = f"{card.parent.name}/{spec.get('dept') or card.stem}"
                if str(spec.get("minister") or "") == asset_id:
                    blockers.append(f"在岗卡「{label}」部长")
                if asset_id in [str(x) for x in (spec.get("experts") or [])]:
                    blockers.append(f"在岗卡「{label}」专家")
        for other in registry.get("assets", []):
            if str(other.get("id")) == asset_id:
                continue
            if asset_id in [str(x) for x in (other.get("used_by") or [])]:
                blockers.append(f"被资产「{other.get('name') or other.get('id')}」引用")
    else:
        used_by = [str(x) for x in (entry.get("used_by") or []) if str(x).strip()]
        if used_by:
            blockers.append(f"被 {'、'.join(used_by)} 引用")
    return blockers


def delete_plan(asset_id: str) -> dict[str, Any]:
    """删除前校验：资产存在、未被引用、路径在仓库内。不落盘。"""
    registry = _registry()
    entry = next((a for a in registry.get("assets", []) if str(a.get("id")) == asset_id), None)
    if entry is None:
        return {"status": "FAIL", "code": "ASSET_NOT_FOUND", "message": f"资产不存在：{asset_id}"}
    kind = str(entry.get("kind") or "")
    if kind not in KIND_DIRS:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"暂不支持删除该类型：{kind}"}
    blockers = list(_delete_blockers(entry, registry))
    try:
        for item in asset_guard.delete_blockers(asset_id):
            if item.startswith("资产不存在") or item in blockers:
                continue
            blockers.append(item)
    except Exception:  # noqa: BLE001
        pass
    if blockers:
        return {
            "status": "FAIL",
            "code": "ASSET_IN_USE",
            "message": "资产仍被引用，不能删除：" + "；".join(dict.fromkeys(blockers)),
        }
    rel = str(entry.get("path") or "").strip()
    if not rel:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": "注册表条目缺少 path"}
    root = REPO_ROOT.resolve()
    target = (REPO_ROOT / rel).resolve()
    if root not in target.parents:
        return {"status": "FAIL", "code": "VALIDATION_FAILED", "message": f"路径不在仓库内：{rel}"}
    return {
        "status": "PASS",
        "id": asset_id,
        "kind": kind,
        "name": str(entry.get("name") or asset_id),
        "target": str(target),
        "registry_target": str(REGISTRY_PATH),
    }


def delete_asset(asset_id: str, authorization: str = "") -> dict[str, Any]:
    """删除资产：先去注册表登记的文件，再改注册表；每一步都走审计。"""
    plan = delete_plan(asset_id)
    if plan.get("status") != "PASS":
        return plan
    file_receipt = delete_guarded(
        {
            "target": plan["target"],
            "risk": "high",
            "requester": "asset-delete",
            "authorization": authorization,
            "extra": {"kind": plan["kind"], "asset_id": asset_id},
        }
    )
    if file_receipt.get("status") != "committed":
        return {
            "status": "FAIL",
            "code": file_receipt.get("status") or "DELETE_FAILED",
            "message": "删除资产文件失败",
            "op": file_receipt,
        }
    with registry_lock(registry_path=REGISTRY_PATH):
        registry = _registry()
        registry["assets"] = [
            a for a in registry.get("assets", []) if str(a.get("id")) != asset_id
        ]
        reg_receipt = write_guarded(
            {
                "target": str(REGISTRY_PATH),
                "payload": yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
                "risk": "high",
                "requester": "asset-delete",
                "authorization": authorization,
                "extra": {"kind": "asset_delete", "asset_id": asset_id},
            }
        )
    if reg_receipt.get("status") != "committed":
        return {
            "status": "FAIL",
            "code": reg_receipt.get("status") or "WRITE_FAILED",
            "message": "资产文件已删除，但注册表更新失败",
            "partial": True,
            "files": [plan["target"]],
            "registry": reg_receipt,
        }
    return {
        "status": "deleted",
        "id": asset_id,
        "name": plan["name"],
        "kind": plan["kind"],
        "files": [plan["target"], str(REGISTRY_PATH)],
        "receipt": file_receipt,
        "registry": reg_receipt,
    }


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
    p_validate.add_argument("--id", default="", help="英文 id；中文名时必填")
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
        result = validate(args.kind, args.name, args.scope, extra, args.id)
    elif args.command == "simulate":
        result = simulate(args.id)
    else:
        result = deploy(args.plan, args.authorization)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
