"""部门清单只能有一份，部长人选不许在前端写死。

线上踩过两次：
一、app.js 里写着一张 `DEPT_MINISTER = {gm: 'reviewer', ...}`，那是投资项目的人。
   于是在任何项目点「更换部长」，候选池里只有别人家的专家；新建项目更是直接
   把这五个人写成新项目的部长——换台机器 clone 仓库，错得一模一样。
二、部门名、部门职能在 app.js / bootstrap.py / staffing_edit.py 各存一版，
   改一处漏两处，项目用了别的部门集就退化成英文 id。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOVERNANCE_DIR = REPO_ROOT / "07-assets" / "services" / "governance"


def _departments():
    if str(GOVERNANCE_DIR) not in sys.path:
        sys.path.insert(0, str(GOVERNANCE_DIR))
    spec = importlib.util.spec_from_file_location("gov_departments", GOVERNANCE_DIR / "departments.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_registry_declares_the_five_standard_departments():
    rows = _departments().load()
    assert [d["id"] for d in rows] == ["gm", "general", "market", "product", "rd"]
    assert all(d["name"] and d["role"] for d in rows)
    # 名字是给人看的，翻了就得是中文，不能退化成 id
    assert rows[0]["name"] == "总经办"


def test_loader_survives_a_missing_file(monkeypatch, tmp_path):
    """文件丢了也要给出五个标准部门，页面不能整个空掉。"""
    module = _departments()
    monkeypatch.setattr(module, "PATH", tmp_path / "nope.yaml")
    monkeypatch.setattr(module, "_cache", None)
    assert [d["id"] for d in module.load()] == ["gm", "general", "market", "product", "rd"]


def test_no_module_redeclares_department_ids():
    """消费方只许读文件，不许再写一版常量。"""
    for rel in ("07-assets/tools/project-bootstrap/bootstrap.py", "web/staffing_edit.py"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert '"gm", "general"' not in text, rel
        assert "'gm', 'general'" not in text, rel


def test_frontend_has_no_hardcoded_minister_roster():
    """部长是项目编制里的事实，不是前端常量：写死就一定会串项目。"""
    text = (REPO_ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "DEPT_MINISTER" not in text
    assert "MINISTER_IDS" not in text


def test_registry_declares_fixed_ministers():
    """每个部门一位固定部长：新建项目默认接入，设置部长下拉只给这一位。"""
    module = _departments()
    rows = {d["id"]: d for d in module.load()}
    assert rows["gm"]["minister"] == "reviewer"
    assert rows["general"]["minister"] == "zong-he-bu"
    assert rows["market"]["minister"] == "shi-chang-bo"
    assert rows["product"]["minister"] == "chan-ping-bo"
    assert rows["rd"]["minister"] == "yan-fa-bu"
    assert module.default_minister("rd") == "yan-fa-bu"
    assert module.is_default_minister("gm", "reviewer") is True
    assert module.is_default_minister("gm", "zong-he-bu") is False

