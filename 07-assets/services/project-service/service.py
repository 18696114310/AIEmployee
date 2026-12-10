"""项目服务：registerProject 与 setStaffing。部长管人，专家做事，两者不能是同一人。"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import yaml

SERVICE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = SERVICE_DIR.parent
REPO_ROOT = ASSETS_DIR.parent
GOVERNANCE_DIR = ASSETS_DIR / "services" / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))
from write_channel import write_guarded  # noqa: E402


def registerProject(spec: dict[str, Any]) -> bool:
    """项目上线写 service.yaml；closed 项目不再接收消息。"""
    project = spec.get("id", "")
    directory = REPO_ROOT / "10-projects" / project
    if not project or not directory.is_dir() or directory.name != project:
        return False
    if spec.get("status") == "closed" or (directory / "service.yaml").exists() and yaml.safe_load(
        (directory / "service.yaml").read_text(encoding="utf-8")
    ).get("status") == "closed":
        return False
    receipt = write_guarded(
        {
            "target": str(directory / "service.yaml"),
            "payload": yaml.safe_dump(spec, allow_unicode=True, sort_keys=False),
            "risk": "low",
            "requester": "project-service",
        }
    )
    return receipt["status"] == "committed"


def setStaffing(
    project: str,
    dept: str,
    minister: str,
    experts: list[str],
    authorization: str = "",
) -> bool:
    """换岗改在岗卡：专家卡要在册，管人与做事不同人。高风险需要授权编号。"""
    if not minister or minister in experts or len(experts) != len(set(experts)):
        return False
    for expert in [minister, *experts]:
        if not (REPO_ROOT / "06-experts" / expert / "expert.md").exists():
            return False
    target = REPO_ROOT / "08-staffing" / project / f"{dept}.yaml"
    receipt = write_guarded(
        {
            "target": str(target),
            "payload": yaml.safe_dump(
                {"project": project, "dept": dept, "minister": minister, "experts": experts, "status": "active"},
                allow_unicode=True,
                sort_keys=False,
            ),
            "risk": "high",
            "requester": "project-service",
            "authorization": authorization,
        }
    )
    return receipt["status"] == "committed"
