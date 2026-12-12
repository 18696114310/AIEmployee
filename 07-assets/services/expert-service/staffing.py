"""在岗卡：一个项目此刻谁能被派单。读 08-staffing/<project>/*.yaml。

跨系统调用没有工位，但必须有归属：结论要落到某个项目的某个人身上。
这里只回答一个问题——这个人是不是这个项目编制里的人。

部长也算编制成员：净值排查第 3 步本来就派给 reviewer 复核，
所以这里只挡「根本不在编制里」的人，不按部长/专家分工拦。
"""
from __future__ import annotations

from typing import Any

import yaml

from config import REPO_ROOT

STAFFING_DIR = REPO_ROOT / "08-staffing"


def _cards(project: str) -> list[dict[str, Any]]:
    """一个项目一个目录，一部门一张卡。目录不在就返回空表，不报错。"""
    folder = STAFFING_DIR / project
    if not project or not folder.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.yaml")):
        spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(spec, dict):
            continue
        spec.setdefault("dept", path.stem)
        out.append(spec)
    return out


def departments(project: str) -> dict[str, dict[str, Any]]:
    return {str(card.get("dept")): card for card in _cards(project)}


def roster(project: str) -> set[str]:
    """项目编制里的所有人：各部部长 + 各部门专家。空集表示项目没建在岗卡。"""
    people: set[str] = set()
    for card in _cards(project):
        minister = str(card.get("minister") or "").strip()
        if minister:
            people.add(minister)
        for expert in card.get("experts") or []:
            name = str(expert).strip()
            if name:
                people.add(name)
    return people


def experts_of(project: str, dept: str) -> set[str]:
    """某个部门能干活的人。岗位卡写了部门就核到这里，没写就核整个项目。"""
    card = departments(project).get(dept)
    if card is None:
        return set()
    people = {str(x).strip() for x in (card.get("experts") or []) if str(x).strip()}
    minister = str(card.get("minister") or "").strip()
    if minister:
        people.add(minister)
    return people


def ministers(project: str) -> set[str]:
    return {
        str(card.get("minister")).strip()
        for card in _cards(project)
        if card.get("minister")
    }


def role(project: str, expert: str) -> str:
    """记账用：这个人是以部长身份还是专家身份被派的。不在编制里返回空串。"""
    for card in _cards(project):
        if str(card.get("minister") or "").strip() == expert:
            return "minister"
        if expert in {str(x).strip() for x in (card.get("experts") or [])}:
            return "expert"
    return ""
