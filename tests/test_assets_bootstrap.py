"""P2：asset-add 起草不落盘、授权后才 deploy；bootstrap 先草稿后上线。"""
from __future__ import annotations

import json
from pathlib import Path

import asset_add
import bootstrap
import onboard

ROOT = Path(__file__).resolve().parents[1]


def test_validate_does_not_write(data_dir):
    before = set(ROOT.rglob("*"))
    result = asset_add.validate("skill", "new-check", scope=["investment-system"])
    assert result["status"] == "PASS"
    assert result["id"] == "new-check@1.0.0"
    assert not (ROOT / "07-assets/skills/new-check@1.0.0").exists()
    assert set(ROOT.rglob("*")) == before


def test_validate_rejects_duplicate(data_dir):
    result = asset_add.validate("expert", "redteam")
    assert result["status"] == "FAIL"
    assert result["code"] == "ASSET_EXISTS"


def test_simulate_reports_impact(data_dir):
    result = asset_add.simulate("variance-triage@1.0.0")
    assert result["status"] == "PASS"
    assert "redteam" in result["affected_experts"]


def test_deploy_requires_authorization(data_dir, monkeypatch, tmp_path):
    registry_copy = tmp_path / "registry.yaml"
    registry_copy.write_text(
        (ROOT / "07-assets/registry/registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(asset_add, "REGISTRY_PATH", registry_copy)
    validated = asset_add.validate("skill", "new-check")
    plan = validated["plan"]
    # 落点改到临时目录，避免测试污染仓库
    plan["target"] = str(tmp_path / "new-check@1.0.0" / "SKILL.md")
    plan["registry_entry"]["path"] = "tmp/new-check@1.0.0"
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    denied = asset_add.deploy(str(plan_path), "")
    assert denied["status"] == "AUTHORIZATION_REQUIRED"

    from write_channel import authorize

    authorize("A-DEPLOY", str(tmp_path))
    done = asset_add.deploy(str(plan_path), "A-DEPLOY")
    assert done["status"] == "deployed"
    assert Path(plan["target"]).exists() is True
    assert "new-check@1.0.0" in registry_copy.read_text(encoding="utf-8")


def test_bootstrap_draft_then_unauthorized(data_dir, tmp_path):
    spec = tmp_path / "spec.yaml"
    spec.write_text(
        """project: investment-system
name: 投资管理系统
departments:
  - id: gm
    minister: reviewer
    experts: [redteam]
  - id: rd
    minister: reviewer
    experts: [senior-dev]
channels: [feishu]
""",
        encoding="utf-8",
    )
    draft = bootstrap.bootstrap(str(spec))
    assert draft["status"] == "DRAFT"
    assert any(d["target"].endswith("service.yaml") for d in draft["plan"]["drafts"])
    denied = bootstrap.bootstrap(str(spec), apply=True)
    assert denied["status"] == "UNAUTHORIZED"


def test_onboard_reports_no_ghost_entries(data_dir):
    result = onboard.check()
    assert result["status"] == "PASS", result["ghosts"]

def test_chinese_name_gets_pinyin_id(data_dir):
    result = asset_add.validate("expert", "钱学森")
    assert result["status"] == "PASS"
    assert result["id"] == "qian-xue-sen"
    assert "钱学森" in result["plan"]["content"]

    suggested = asset_add.suggest_id("红队评审")
    assert suggested["id"] == "hong-dui-ping-shen"
    assert suggested["unknown"] == []


def test_explicit_id_overrides_pinyin(data_dir):
    result = asset_add.validate("expert", "严法布", asset_id="legal-officer")
    assert result["status"] == "PASS"
    assert result["id"] == "legal-officer"


def test_expert_plan_carries_persona_draft(data_dir):
    result = asset_add.validate("expert", "钱学森")
    plan = result["plan"]
    personas = [f for f in plan["extra_files"] if f["role"] == "persona"]
    assert len(personas) == 1
    assert personas[0]["target"].replace("\\", "/").endswith(
        "06-experts/qian-xue-sen/persona.md"
    )
    assert "always_on: false" in personas[0]["content"]
    assert len(plan["files"]) == 3
    assert "status: active" in plan["content"]
    assert "model: ''" in plan["content"]


def test_unknown_pinyin_character_is_not_guessed(data_dir):
    # 生僻字不猜：转不出来就明确报出，让 Owner 手填，而不是建一个错 id。
    result = asset_add.validate("expert", "龘靐")
    assert result["status"] == "FAIL"
    assert result["code"] == "VALIDATION_FAILED"
    assert "龘" in result["message"]


def test_deploy_reports_registry_failure_instead_of_success(data_dir, monkeypatch, tmp_path):
    registry_copy = tmp_path / "registry.yaml"
    registry_copy.write_text(
        (ROOT / "07-assets/registry/registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(asset_add, "REGISTRY_PATH", registry_copy)
    validated = asset_add.validate("skill", "card-only")
    plan = validated["plan"]
    plan["target"] = str(tmp_path / "card-only@1.0.0" / "SKILL.md")
    plan["registry_entry"]["path"] = "tmp/card-only@1.0.0"

    from write_channel import authorize

    # 只放行卡文件，不放行注册表：注册表那一次必须被如实报出来。
    authorize("A-CARD-ONLY", str(tmp_path / "card-only@1.0.0"))
    denied = asset_add.deploy_plan(plan, "A-CARD-ONLY")
    assert denied["status"] == "AUTHORIZATION_REQUIRED"
    assert denied["partial"] is True
    assert Path(plan["target"]).exists()
    assert "card-only@1.0.0" not in registry_copy.read_text(encoding="utf-8")
