"""onboard 自检：注册表与磁盘双向核对，报告幽灵条目。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

TOOL_DIR = Path(__file__).resolve().parent
ASSETS_DIR = TOOL_DIR.parent
REPO_ROOT = ASSETS_DIR.parent
REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
SCAN_DIRS = {
    "expert": (REPO_ROOT / "06-experts", "expert.md"),
    "skill": (REPO_ROOT / "07-assets" / "skills", "SKILL.md"),
    "memory": (REPO_ROOT / "07-assets" / "memory", "MEMORY.md"),
    "sop": (REPO_ROOT / "07-assets" / "sop", "SOP.md"),
    "tool": (REPO_ROOT / "07-assets" / "tools", "TOOL.md"),
}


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

    return {"status": "FAIL" if ghosts else "PASS", "ghosts": ghosts, "checked": len(entries)}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False, indent=2))
