"""部长行「添加专家」入口的写通道测试。

隔离：把排班根与专家目录指到 tmp_path，写盘审计走 data_dir，不碰真实文件。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def edit_mod(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("staffing_edit", ROOT / "web" / "staffing_edit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    staffing = tmp_path / "08-staffing" / "investment-system"
    staffing.mkdir(parents=True)
    (staffing / "gm.yaml").write_text(
        "project: investment-system\ndept: gm\nminister: reviewer\nexperts: [redteam]\nstatus: active\n",
        encoding="utf-8",
    )
    experts = tmp_path / "06-experts"
    for eid in ("redteam", "reviewer", "senior-dev", "data-researcher"):
        d = experts / eid
        d.mkdir(parents=True)
        (d / "expert.md").write_text(f"---\nid: {eid}\nkind: expert\n---\n\n# {eid}\n", encoding="utf-8")
    monkeypatch.setattr(mod, "STAFFING_ROOT", tmp_path / "08-staffing")
    monkeypatch.setattr(mod, "EXPERTS_DIR", experts)
    return mod, staffing / "gm.yaml"


def _experts(card: Path) -> list[str]:
    return [str(x) for x in (yaml.safe_load(card.read_text(encoding="utf-8")) or {}).get("experts", [])]


def test_add_expert_appends_and_keeps_other_fields(edit_mod):
    mod, card = edit_mod
    res = mod.add_expert("investment-system", "gm", "senior-dev", requester="test")
    assert res["changed"] is True
    assert _experts(card) == ["redteam", "senior-dev"]
    spec = yaml.safe_load(card.read_text(encoding="utf-8"))
    assert spec["minister"] == "reviewer" and spec["status"] == "active"


def test_add_expert_idempotent(edit_mod):
    mod, card = edit_mod
    assert mod.add_expert("investment-system", "gm", "redteam", requester="test")["changed"] is False
    assert _experts(card) == ["redteam"]


def test_add_expert_rejects_minister_and_unknown(edit_mod):
    mod, card = edit_mod
    with pytest.raises(mod.EditError) as e:
        mod.add_expert("investment-system", "gm", "reviewer", requester="test")
    assert e.value.code == "IS_MINISTER"
    with pytest.raises(mod.EditError) as e:
        mod.add_expert("investment-system", "gm", "no-such", requester="test")
    assert e.value.code == "EXPERT_NOT_FOUND"


def test_remove_expert_keeps_person(edit_mod):
    mod, card = edit_mod
    res = mod.remove_expert("investment-system", "gm", "redteam", requester="test")
    assert res["changed"] is True
    assert _experts(card) == []
    # 人本身没删
    assert (edit_mod[0].EXPERTS_DIR / "redteam" / "expert.md").exists()


def test_write_is_audited(edit_mod, data_dir):
    mod, card = edit_mod
    mod.add_expert("investment-system", "gm", "data-researcher", requester="web-console")
    audit = data_dir / "audit.log"
    assert audit.exists()
    text = audit.read_text(encoding="utf-8")
    assert "staffing.add_expert" in text and "gm:data-researcher" in text


def test_add_expert_rejects_fixed_minister(edit_mod):
    """固定部长不进专家席：评审官是总经办固定部长，不能加到别的部门当专家。"""
    mod, card = edit_mod
    with pytest.raises(mod.EditError) as e:
        mod.add_expert("investment-system", "rd", "reviewer", requester="test")
    assert e.value.code == "IS_MINISTER"

