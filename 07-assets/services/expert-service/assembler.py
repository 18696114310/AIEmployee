"""装配器：读专家卡、人格、SOP、记忆和技能，产出 system 与 tools。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from config import EXPERTS_DIR, REPO_ROOT, load_registry
from tools import READ_CONTEXT_SCHEMA, SUBMIT_FINDING_SCHEMA

FRONTMATTER_SEP = "---"


def _split_frontmatter(path: Path) -> str:
    """只取正文，frontmatter 留给注册表与自检工具。"""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if lines and lines[0].strip() == FRONTMATTER_SEP:
        for i in range(1, len(lines)):
            if lines[i].strip() == FRONTMATTER_SEP:
                return "\n".join(lines[i + 1 :]).strip()
    return text.strip()


def assemble(expert: str, question: str, project: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    card = EXPERTS_DIR / expert / "expert.md"
    if not card.exists():
        raise FileNotFoundError(f"EXPERT_CARD_MISSING: {expert}")
    parts = [
        _split_frontmatter(card),
        _split_frontmatter(EXPERTS_DIR / expert / "persona.md"),
    ]

    registry = load_registry()
    for asset in registry.get("assets", []):
        relative = asset.get("path", "")
        path = REPO_ROOT / relative if relative else None
        if path is None or not path.exists():
            continue
        kind = asset.get("kind")
        if kind == "skill":
            tags = asset.get("tags") or []
            hit = any(tag and tag in question for tag in tags)
            if asset.get("always_on") or hit:
                body = path / "SKILL.md"
                if body.exists():
                    parts.append(_split_frontmatter(body))
        elif kind == "sop":
            body = path / "SOP.md"
            if body.exists():
                parts.append(_split_frontmatter(body))
        elif kind == "memory":
            scope = asset.get("scope") or []
            if project in scope:
                body = path / "MEMORY.md"
                if body.exists():
                    parts.append(_split_frontmatter(body))

    return "\n\n".join(p for p in parts if p), [SUBMIT_FINDING_SCHEMA, READ_CONTEXT_SCHEMA]
