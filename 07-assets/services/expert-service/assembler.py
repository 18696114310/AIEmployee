"""装配器：读专家卡、人格、SOP、记忆和技能，产出 system 与 tools。

只装属于这个专家的资产。归属有两条来源，互不替代：
① 注册表 used_by 直接点了他的名字；② SOP 步骤表里他负责某一步。
只按 ① 查，nav-audit 会从三张专家名下全漏掉——那份 SOP 的 used_by 写的是项目。
"""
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


def _step_experts(sop_dir: Path) -> set[str]:
    """SOP 正文「| step | expert |」表里点到的人。没有这张表就返回空集。"""
    body = sop_dir / "SOP.md"
    if not body.exists():
        return set()
    people: set[str] = set()
    header: list[str] = []
    for line in body.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not header:
            header = [c.lower() for c in cells]
            continue
        if "expert" not in header:
            continue
        if all(set(c) <= set("-: ") for c in cells if c):
            continue
        index = header.index("expert")
        if index < len(cells) and cells[index]:
            people.add(cells[index])
    return people


def _belongs(asset: dict[str, Any], expert: str, project: str | None, path: Path) -> bool:
    """这条资产该不该装给这个专家。"""
    kind = asset.get("kind")
    used_by = {str(x).strip() for x in (asset.get("used_by") or [])}
    if kind == "memory":
        # 记忆是项目级的：scope 决定读哪一份，used_by 声明谁会读到。
        if project not in (asset.get("scope") or []):
            return False
        return not used_by or expert in used_by
    if kind == "sop":
        return expert in used_by or expert in _step_experts(path)
    if kind == "skill":
        return expert in used_by
    return False


def assemble(expert: str, question: str, project: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    card = EXPERTS_DIR / expert / "expert.md"
    if not card.exists():
        raise FileNotFoundError(f"EXPERT_CARD_MISSING: {expert}")
    parts = [
        _split_frontmatter(card),
        _split_frontmatter(EXPERTS_DIR / expert / "persona.md")
        if (EXPERTS_DIR / expert / "persona.md").exists()
        else "",
    ]

    registry = load_registry()
    injected: list[str] = []
    for asset in registry.get("assets", []):
        relative = asset.get("path", "")
        path = REPO_ROOT / relative if relative else None
        if path is None or not path.exists():
            continue
        if not _belongs(asset, expert, project, path):
            continue
        kind = asset.get("kind")
        if kind == "skill":
            tags = asset.get("tags") or []
            hit = any(tag and tag in question for tag in tags)
            if not (asset.get("always_on") or hit):
                continue
            body = path / "SKILL.md"
            if body.exists():
                parts.append(_split_frontmatter(body))
                injected.append(str(asset.get("id")))
        elif kind == "sop":
            body = path / "SOP.md"
            if body.exists():
                parts.append(_split_frontmatter(body))
                injected.append(str(asset.get("id")))
        elif kind == "memory":
            body = path / "MEMORY.md"
            if body.exists():
                parts.append(_split_frontmatter(body))
                injected.append(str(asset.get("id")))

    # 装配结果留一行痕迹：出问题时能判断是人格不够，还是知识根本就没装上。
    if not injected:
        parts.append("本次没有装配到该专家的技能、流程与记忆。证据不足时直接说明，不要编造依据。")
    return "\n\n".join(p for p in parts if p), [SUBMIT_FINDING_SCHEMA, READ_CONTEXT_SCHEMA]
