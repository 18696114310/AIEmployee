"""专家写通道：改卡、停用/恢复、新建、资产挂载。全部落盘到临时副本，不碰真仓库。"""
from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_expert_edit", ROOT / "web/expert_edit.py")
expert_edit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(expert_edit)


@pytest.fixture
def repo(tmp_path, monkeypatch, data_dir):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "06-experts", root / "06-experts")
    registry = root / "07-assets" / "registry" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    shutil.copy(ROOT / "07-assets" / "registry" / "registry.yaml", registry)
    monkeypatch.setattr(expert_edit, "EXPERTS_DIR", root / "06-experts")
    monkeypatch.setattr(expert_edit, "REGISTRY_PATH", registry)
    return root


def _audit(data_dir):
    path = data_dir / "audit.log"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_load_returns_editable_fields(repo):
    data = expert_edit.load("reviewer")
    assert data["name"]  # 姓名会被人改，断言「读得出来」而不是某个具体名字
    assert data["status"] == "active"
    assert "peer-review" in data["expertise"]
    assert "裁决" in data["sections"]["职责"]
    assert data["sections"]["边界"]
    assert data["persona"]["always_on"] is True
    assert data["persona"]["body"]


def test_save_keeps_unknown_frontmatter(repo):
    """改姓名不能让 used_by / source_of_truth 掉。"""
    expert_edit.save("reviewer", {"name": "评审官"})
    front, body = expert_edit._parse(
        (repo / "06-experts/reviewer/expert.md").read_text(encoding="utf-8")
    )
    assert front["name"] == "评审官"
    assert front["used_by"] == ["investment-system"]
    assert front["source_of_truth"] is True
    assert front["kind"] == "expert"
    assert "# 评审官" in body


def test_save_sections_and_expertise(repo):
    data = expert_edit.save(
        "redteam",
        {"expertise": "异常研判, 风险识别", "sections": {"职责": "只看偏差，不看印象。"}},
    )
    assert data["expertise"] == ["异常研判", "风险识别"]
    assert data["sections"]["职责"] == "只看偏差，不看印象。"
    assert data["sections"]["边界"]


def test_save_persona(repo):
    data = expert_edit.save(
        "redteam", {"persona": {"always_on": False, "body": "你只挑刺，不圆场。"}}
    )
    assert data["persona"]["body"] == "你只挑刺，不圆场。"
    assert data["persona"]["always_on"] is False


def test_retire_and_revive(repo):
    assert expert_edit.set_status("reviewer", "retired")["status"] == "retired"
    assert expert_edit.load("reviewer")["status"] == "retired"
    assert expert_edit.set_status("reviewer", "active")["status"] == "active"
    with pytest.raises(expert_edit.EditError) as err:
        expert_edit.set_status("reviewer", "gone")
    assert err.value.code == "STATUS_INVALID"


def test_create_expert_writes_card_and_registry(repo):
    data = expert_edit.create(
        {
            "id": "data-auditor",
            "name": "数据审计",
            "expertise": ["对账"],
            "sections": {"职责": "核账。"},
            "persona": {"body": "你只认数。"},
        }
    )
    assert data["id"] == "data-auditor"
    assert data["status"] == "active"
    card = (repo / "06-experts/data-auditor/expert.md").read_text(encoding="utf-8")
    assert "name: 数据审计" in card
    assert "## 输入" in card
    registry = yaml.safe_load(
        (repo / "07-assets/registry/registry.yaml").read_text(encoding="utf-8")
    )
    assert "data-auditor" in [a["id"] for a in registry["assets"]]


def test_create_rejects_duplicate_and_bad_id(repo):
    with pytest.raises(expert_edit.EditError) as err:
        expert_edit.create({"id": "reviewer", "name": "重复"})
    assert err.value.code == "EXPERT_EXISTS"
    for bad in ("../etc", "Reviewer", "a b", ""):
        with pytest.raises(expert_edit.EditError) as err:
            expert_edit.load(bad)
        assert err.value.code == "EXPERT_ID_INVALID"


def test_bind_asset_toggles_used_by(repo):
    assert "reviewer" not in expert_edit._asset_used_by("read-context@1.0.0")
    expert_edit.bind_asset("reviewer", "read-context@1.0.0", True)
    assert "reviewer" in expert_edit._asset_used_by("read-context@1.0.0")
    expert_edit.bind_asset("reviewer", "read-context@1.0.0", False)
    assert "reviewer" not in expert_edit._asset_used_by("read-context@1.0.0")


def test_set_asset_used_by_replaces_list(repo):
    expert_edit.set_asset_used_by("investigate@1.0.0", ["redteam"])
    assert expert_edit._asset_used_by("investigate@1.0.0") == ["redteam"]
    registry = (repo / "07-assets/registry/registry.yaml").read_text(encoding="utf-8")
    # 只改一条资产的 used_by，其他条目不能被写坏
    assert "redteam" in [a["id"] for a in yaml.safe_load(registry)["assets"]]


def test_audit_records_every_write(repo, data_dir):
    expert_edit.save("reviewer", {"name": "评审官"})
    expert_edit.bind_asset("reviewer", "read-context@1.0.0", True)
    entries = _audit(data_dir)
    assert any(e.get("action") == "expert.save" for e in entries)
    assert any(e.get("action") == "asset.used_by" for e in entries)
    assert all(e.get("risk") == "low" for e in entries if e.get("status") == "committed")
    assert {e.get("status") for e in entries} >= {"pending", "committed"}


def test_experts_index_lists_all(repo):
    ids = [e["id"] for e in expert_edit.experts_index()]
    assert set(ids) >= {"redteam", "reviewer", "senior-dev"}
