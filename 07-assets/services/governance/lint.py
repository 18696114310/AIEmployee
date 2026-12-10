"""旁路直写拦截：除 write_channel 自己和测试外，源码里不许直接写文件。"""
from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
ALLOWLIST = {
    "07-assets/services/governance/write_channel.py",
}
PATTERNS = [
    re.compile(r"\.write_text\("),
    re.compile(r"\.write_bytes\("),
    re.compile(r"\bopen\([^\n]*['\"](?:w|a|wb|ab)['\"]"),
]


def scan() -> list[str]:
    """返回违规的相对路径列表。"""
    violations: list[str] = []
    for path in sorted((REPO_ROOT / "07-assets").rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in ALLOWLIST:
            continue
        text = path.read_text(encoding="utf-8")
        if any(p.search(text) for p in PATTERNS):
            violations.append(relative)
    return violations
