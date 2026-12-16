"""专家的写通道：改卡、停用/恢复、新建、挂载资产。

正本在文件里：专家卡 06-experts/<id>/expert.md、人格同目录 persona.md、
编号与归属在 07-assets/registry/registry.yaml。
所有落盘都过 write_guarded(risk="low")：免授权编号，但 pending / committed 两条审计照写。
"""
from __future__ import annotations

import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
GOVERNANCE_DIR = REPO_ROOT / "07-assets" / "services" / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))

from write_channel import write_guarded  # noqa: E402
import asset_guard  # noqa: E402
from asset_registry import registry_lock  # noqa: E402

EXPERTS_DIR = REPO_ROOT / "06-experts"
REGISTRY_PATH = REPO_ROOT / "07-assets" / "registry" / "registry.yaml"
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")
SECTIONS = ("职责", "输入", "输出", "边界")
ASSET_KINDS = ("skill", "sop", "tool", "memory")
FRONT_ORDER = (
    "id",
    "kind",
    "name",
    "version",
    "expertise",
    "used_by",
    "status",
    "model",
    "source_of_truth",
)


class EditError(Exception):
    """带错误码的编辑失败，网关直接映射成 400。"""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _inline(value: Any) -> str:
    """列表走 flow style；标量走 safe_dump 但要剥掉行尾的文档结束符 `...`。

    直接对标量 safe_dump 会得到 "reviewer\\n...\\n"，拼进 frontmatter 就把 YAML 写坏。
    """
    if isinstance(value, (list, tuple)):
        return yaml.safe_dump(
            list(value), allow_unicode=True, default_flow_style=True, width=1 << 20
        ).strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).replace("\n", " ").strip()
    dumped = yaml.safe_dump(text, allow_unicode=True, width=1 << 20).strip()
    if dumped.endswith("..."):
        dumped = dumped[:-3].rstrip()
    return dumped


def _parse(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            return (yaml.safe_load(parts[1]) or {}), parts[2]
    return {}, text


def _render_front(front: dict[str, Any]) -> str:
    keys = [k for k in FRONT_ORDER if k in front]
    keys += [k for k in front if k not in FRONT_ORDER]
    lines: list[str] = []
    for key in keys:
        value = front[key]
        if isinstance(value, bool):
            lines.append(f"{key}: {'true' if value else 'false'}")
        elif isinstance(value, (list, tuple)):
            lines.append(f"{key}: {_inline(list(value))}")
        else:
            lines.append(f"{key}: {_inline(value)}")
    return "\n".join(lines)


def _section_raw(raw: str, title: str) -> str:
    marker = f"## {title}"
    if marker not in raw:
        return ""
    body = raw.split(marker, 1)[1].split("\n## ", 1)[0]
    return body.strip("\n").strip()


def _write(path: Path, text: str, requester: str, action: str, subject: str) -> dict[str, Any]:
    receipt = write_guarded(
        {
            "target": str(path),
            "payload": text,
            "risk": "low",
            "requester": requester,
            "extra": {"action": action, "subject": subject, "at": _now_iso()},
        }
    )
    if receipt.get("status") != "committed":
        raise EditError("WRITE_FAILED", str(receipt.get("status")))
    return receipt


def _check_id(expert_id: str) -> str:
    expert_id = str(expert_id or "").strip()
    if not expert_id or not ID_PATTERN.fullmatch(expert_id):
        raise EditError("EXPERT_ID_INVALID", "id 只能是小写字母、数字与连字符")
    return expert_id


def load(expert_id: str) -> dict[str, Any]:
    """读一位专家的全部可编辑字段。"""
    expert_id = _check_id(expert_id)
    card = EXPERTS_DIR / expert_id / "expert.md"
    if not card.exists():
        raise EditError("EXPERT_NOT_FOUND", expert_id)
    front, body = _parse(card.read_text(encoding="utf-8"))
    persona_path = EXPERTS_DIR / expert_id / "persona.md"
    if persona_path.exists():
        pfront, pbody = _parse(persona_path.read_text(encoding="utf-8"))
    else:
        pfront, pbody = {}, ""
    return {
        "id": expert_id,
        "name": str(front.get("name") or expert_id),
        "expertise": [str(x) for x in (front.get("expertise") or [])],
        "status": str(front.get("status") or "active"),
        "model": str(front.get("model") or ""),
        "sections": {title: _section_raw(body, title) for title in SECTIONS},
        "persona": {
            "always_on": bool(pfront.get("always_on")),
            "body": pbody.strip(),
        },
    }


def _normalize_sections(raw: Any) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise EditError("SECTION_INVALID")
    out: dict[str, str] = {}
    for title, value in raw.items():
        if title not in SECTIONS:
            raise EditError("SECTION_UNKNOWN", str(title))
        out[title] = str(value or "").strip()
    return out


def _normalize_expertise(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = re.split(r"[,，、]", raw)
    if not isinstance(raw, (list, tuple)):
        raise EditError("EXPERTISE_INVALID")
    seen: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def save(expert_id: str, patch: dict[str, Any], requester: str = "web") -> dict[str, Any]:
    """改姓名、能力标签、职责/输入/输出/边界、人格正文。id 不可改。"""
    expert_id = _check_id(expert_id)
    current = load(expert_id)
    card = EXPERTS_DIR / expert_id / "expert.md"
    front, _ = _parse(card.read_text(encoding="utf-8"))

    name = str(patch.get("name", current["name"])).strip() or current["name"]
    expertise = (
        _normalize_expertise(patch["expertise"])
        if "expertise" in patch
        else current["expertise"]
    )
    sections = {**current["sections"], **_normalize_sections(patch.get("sections"))}
    model = str(patch.get("model", current["model"])).strip()

    body_parts = [f"# {name}", ""]
    for title in SECTIONS:
        body_parts.append(f"## {title}")
        body_parts.append(sections.get(title) or "待补充。")
        body_parts.append("")
    front["name"] = name
    front["expertise"] = expertise
    front["model"] = model
    text = f"---\n{_render_front(front)}\n---\n\n" + "\n".join(body_parts).rstrip() + "\n"
    _write(card, text, requester, "expert.save", expert_id)

    if "persona" in patch:
        persona_patch = patch.get("persona") or {}
        body = str(persona_patch.get("body", current["persona"]["body"])).strip()
        always_on = bool(persona_patch.get("always_on", current["persona"]["always_on"]))
        persona_path = EXPERTS_DIR / expert_id / "persona.md"
        persona_text = (
            f"---\nalways_on: {'true' if always_on else 'false'}\n---\n\n{body}\n"
        )
        _write(persona_path, persona_text, requester, "persona.save", expert_id)

    return load(expert_id)


def set_status(expert_id: str, status: str, requester: str = "web") -> dict[str, Any]:
    """停用或恢复。只改卡上的 status，座位与资产归属一律不动。"""
    expert_id = _check_id(expert_id)
    if status not in ("active", "retired"):
        raise EditError("STATUS_INVALID", status)
    if not (EXPERTS_DIR / expert_id / "expert.md").exists():
        raise EditError("EXPERT_NOT_FOUND", expert_id)
    card = EXPERTS_DIR / expert_id / "expert.md"
    front, body = _parse(card.read_text(encoding="utf-8"))
    front["status"] = status
    text = f"---\n{_render_front(front)}\n---\n\n{body.strip()}\n"
    _write(card, text, requester, f"expert.{status}", expert_id)
    return load(expert_id)


def _registry_text() -> str:
    return REGISTRY_PATH.read_text(encoding="utf-8")


def _asset_block(lines: list[str], asset_id: str) -> tuple[int, int]:
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("- id:") and stripped[5:].strip() == asset_id:
            start = index
            break
    if start is None:
        raise EditError("ASSET_NOT_FOUND", asset_id)
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].strip().startswith("- id:"):
            end = index
            break
    return start, end


def _asset_used_by(asset_id: str) -> list[str]:
    lines = _registry_text().splitlines()
    start, end = _asset_block(lines, asset_id)
    for index in range(start, end):
        stripped = lines[index].strip()
        if stripped.startswith("used_by:"):
            parsed = yaml.safe_load(stripped.split(":", 1)[1].strip()) or []
            return [str(x) for x in parsed]
    return []


def _write_registry(lines: list[str], requester: str, action: str, subject: str) -> None:
    text = "\n".join(lines).rstrip("\n") + "\n"
    _write(REGISTRY_PATH, text, requester, action, subject)


def _write_used_by_locked(
    asset_id: str, clean: list[str], requester: str
) -> list[str]:
    """调用方必须已持有注册表锁：只改自己条目的 used_by，其他条目原样保留。"""
    lines = _registry_text().splitlines()
    start, end = _asset_block(lines, asset_id)
    rendered = f"  used_by: {_inline(clean)}"
    # 整块替换 used_by：键这一行加上下面缩进的 "- xxx" 子项。
    # 旧代码只改键行、留下子项，写出 "used_by: []" 后还挂着 "- redteam"，
    # YAML 解析直接失败，资产库整页 500，专家抽屉的增删自然全不生效。
    insert_at = end
    for index in range(start, end):
        if lines[index].strip().startswith("used_by:"):
            stop = index + 1
            while stop < end and lines[stop].strip().startswith("- "):
                stop += 1
            lines[index:stop] = [rendered]
            insert_at = -1
            break
    if insert_at == end:
        lines.insert(end, rendered)
    _write_registry(lines, requester, "asset.used_by", asset_id)
    return clean


def set_asset_used_by(
    asset_id: str, used_by: list[str], requester: str = "web"
) -> list[str]:
    """直接覆盖某个资产的归属列表。资产池页用它。"""
    clean: list[str] = []
    for item in used_by or []:
        text = str(item or "").strip()
        if text and text not in clean:
            clean.append(text)
    with registry_lock(registry_path=REGISTRY_PATH):
        _asset_block(_registry_text().splitlines(), asset_id)  # 不存在的资产先报 ASSET_NOT_FOUND
        unknown = asset_guard.validate_used_by(asset_id, clean)
        if unknown:
            raise EditError("USED_BY_UNKNOWN", "归属里引用了不存在的人或项目：" + "、".join(unknown))
        return _write_used_by_locked(asset_id, clean, requester)


def bind_asset(
    expert_id: str, asset_id: str, on: bool, requester: str = "web"
) -> list[str]:
    """把某资产挂到/摘离某专家。专家抽屉里的勾选用它。"""
    expert_id = _check_id(expert_id)
    with registry_lock(registry_path=REGISTRY_PATH):
        current = _asset_used_by(asset_id)
        if on and expert_id not in current:
            current.append(expert_id)
        if not on and expert_id in current:
            current.remove(expert_id)
        return _write_used_by_locked(asset_id, current, requester)


def _asset_indent(lines: list[str]) -> str:
    """跟随文件里现有条目的缩进。

    原来这里写死两个空格，遇到 0 缩进的 registry 就会追加出一条 YAML 非法结构，
    整个文件解析失败，装配器随之崩掉。缩进由文件自己说了算。
    """
    for line in lines:
        if line.strip().startswith("- id:"):
            return line[: len(line) - len(line.lstrip())]
    return ""


def create(payload: dict[str, Any], requester: str = "web") -> dict[str, Any]:
    """新建专家：写卡 + 人格 + registry 登记。排班仍由项目配置决定。"""
    expert_id = _check_id(payload.get("id"))
    name = str(payload.get("name") or "").strip()
    if not name:
        raise EditError("NAME_REQUIRED")
    if (EXPERTS_DIR / expert_id).exists():
        raise EditError("EXPERT_EXISTS", expert_id)
    if any(
        str(a.get("id")) == expert_id for a in (_parse(_registry_text())[0].get("assets") or [])
    ):
        raise EditError("EXPERT_EXISTS", expert_id)

    expertise = _normalize_expertise(payload.get("expertise") or [])
    sections = {**_normalize_sections(payload.get("sections")), **{}}
    front = {
        "id": expert_id,
        "kind": "expert",
        "name": name,
        "version": "1.0.0",
        "expertise": expertise,
        "used_by": [],
        "status": "active",
        "model": str(payload.get("model") or ""),
        "source_of_truth": True,
    }
    body_parts = [f"# {name}", ""]
    for title in SECTIONS:
        body_parts.append(f"## {title}")
        body_parts.append(sections.get(title) or "待补充。")
        body_parts.append("")
    card_text = f"---\n{_render_front(front)}\n---\n\n" + "\n".join(body_parts).rstrip() + "\n"
    _write(EXPERTS_DIR / expert_id / "expert.md", card_text, requester, "expert.create", expert_id)

    persona_patch = payload.get("persona") or {}
    persona_body = str(persona_patch.get("body") or "").strip() or "待补充。"
    always_on = bool(persona_patch.get("always_on"))
    persona_text = (
        f"---\nalways_on: {'true' if always_on else 'false'}\n---\n\n{persona_body}\n"
    )
    _write(
        EXPERTS_DIR / expert_id / "persona.md",
        persona_text,
        requester,
        "persona.create",
        expert_id,
    )

    with registry_lock(registry_path=REGISTRY_PATH):
        lines = _registry_text().rstrip("\n").splitlines()
        indent = _asset_indent(lines)
        entry = "\n".join(
            [
                f"{indent}- id: {expert_id}",
                f"{indent}  kind: expert",
                f"{indent}  version: 1.0.0",
                f"{indent}  path: 06-experts/{expert_id}",
                f"{indent}  used_by: []",
                f"{indent}  always_on: {'true' if always_on else 'false'}",
                f"{indent}  verified_at: {date.today().isoformat()}",
            ]
        )
        lines.extend(entry.splitlines())
        _write_registry(lines, requester, "expert.register", expert_id)
    return load(expert_id)


def experts_index() -> list[dict[str, Any]]:
    """给前端下拉用：id / 姓名 / 状态 / 归属项目。

    `used_by` 必须给出来。部长与专家的人选要按「这个项目自己的人」筛，
    前端拿不到归属就只能硬编码一份名单——跨项目借人正是这么来的。
    """
    out: list[dict[str, Any]] = []
    for card in sorted(EXPERTS_DIR.glob("*/expert.md")):
        front, _ = _parse(card.read_text(encoding="utf-8"))
        out.append(
            {
                "id": card.parent.name,
                "name": str(front.get("name") or card.parent.name),
                "status": str(front.get("status") or "active"),
                "used_by": [
                    str(x).strip() for x in (front.get("used_by") or []) if str(x).strip()
                ],
            }
        )
    return out
