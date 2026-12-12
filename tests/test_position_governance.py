"""岗位纳入治理：asset-add 能起草岗位卡，onboard 能核对卡与注册表、卡与项目的一致性。

老五类资产是"目录 + 固定文件名"，岗位卡是单文件，所以这里的断言重点在路径规则，
以及在"位子开给谁、开给哪个项目"这件事上自检不许含糊。
"""
from __future__ import annotations

from pathlib import Path

import asset_add
import onboard

ROOT = Path(__file__).resolve().parents[1]


# ---------- asset-add ----------


def test_validate_position_is_single_file_and_unversioned(data_dir):
    result = asset_add.validate(
        "position",
        "probe-position-check",
        extra={
            "name": "探针岗位",
            "project": "investment-system",
            "stage": "nav.probe",
            "expert": "redteam",
        },
    )
    assert result["status"] == "PASS", result
    plan = result["plan"]
    # 岗位按 id 引用，不做多版本快照：id 不带 @1.0.0
    assert plan["id"] == "probe-position-check"
    assert Path(plan["target"]).as_posix().endswith("07-assets/positions/probe-position-check.yaml")
    assert plan["registry_entry"]["path"] == "07-assets/positions/probe-position-check.yaml"
    # 卡里的 project / expert / stage 来自传入值，机器不猜
    assert "project: investment-system" in plan["content"]
    assert "expert: redteam" in plan["content"]
    assert plan["registry_entry"]["used_by"] == ["redteam"]
    # 起草原文件不落盘
    assert not (ROOT / "07-assets/positions/probe-position-check.yaml").exists()


def test_validate_position_leaves_unknown_placeholders(data_dir):
    """没传的占位原样留着：机器不替 Owner 编问题，也不编验收标准。"""
    result = asset_add.validate("position", "probe-position-blank")
    assert result["status"] == "PASS"
    assert "{{question}}" in result["plan"]["content"]
    assert "{{acceptance}}" in result["plan"]["content"]


def test_validate_rejects_duplicate_position(data_dir):
    result = asset_add.validate("position", "nav-anomaly-review")
    assert result["status"] == "FAIL"
    assert result["code"] == "ASSET_EXISTS"


def test_simulate_position_reports_owner_and_project(data_dir):
    result = asset_add.simulate("nav-anomaly-review")
    assert result["status"] == "PASS"
    assert result["affected_experts"] == ["redteam"]
    assert result["affected_projects"] == ["investment-system"]


# ---------- onboard ----------


def _fake_repo(tmp_path, monkeypatch, positions: dict[str, str], provision: str = ""):
    """最小仓库：只在 tmp 里放岗位核对需要的那几个落点。"""
    root = tmp_path / "repo"
    (root / "06-experts" / "redteam").mkdir(parents=True)
    (root / "06-experts" / "redteam" / "expert.md").write_text("---\nid: redteam\n---\n", encoding="utf-8")
    (root / "10-projects" / "investment-system").mkdir(parents=True)
    (root / "10-projects" / "investment-system" / "service.yaml").write_text(
        "id: investment-system\n", encoding="utf-8"
    )
    pos_dir = root / "07-assets" / "positions"
    pos_dir.mkdir(parents=True)
    for name, body in positions.items():
        (pos_dir / f"{name}.yaml").write_text(body, encoding="utf-8")

    provision_path = root / "provision.yaml"
    provision_path.write_text(
        provision or "requesters:\n  - id: investment-system\n", encoding="utf-8"
    )

    registry = root / "07-assets" / "registry" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    entries = "\n".join(
        f"  - id: {name}\n    kind: position\n    path: 07-assets/positions/{name}.yaml\n"
        for name in positions
    )
    registry.write_text(f"version: 1\nassets:\n{entries}", encoding="utf-8")

    monkeypatch.setattr(onboard, "REPO_ROOT", root)
    monkeypatch.setattr(onboard, "POSITIONS_DIR", pos_dir)
    monkeypatch.setattr(onboard, "PROVISION_PATH", provision_path)
    monkeypatch.setattr(onboard, "REGISTRY_PATH", registry)
    monkeypatch.setattr(onboard, "SCAN_DIRS", {})  # 这一组只测岗位
    return root


CARD = """id: {id}
name: 净值异常复核
project: investment-system
stage: nav.anomaly_review
expert: redteam
authority: {authority}
degrade: {degrade}
"""


def test_onboard_passes_healthy_position(tmp_path, monkeypatch, data_dir):
    _fake_repo(
        tmp_path,
        monkeypatch,
        {"nav-anomaly-review": CARD.format(id="nav-anomaly-review", authority="suggest", degrade="escalate")},
    )
    result = onboard.check()
    assert result["status"] == "PASS", result["position_issues"]


def test_onboard_flags_unregistered_position(tmp_path, monkeypatch, data_dir):
    root = _fake_repo(
        tmp_path,
        monkeypatch,
        {"nav-anomaly-review": CARD.format(id="nav-anomaly-review", authority="suggest", degrade="escalate")},
    )
    (root / "07-assets" / "positions" / "ghost-position.yaml").write_text(
        CARD.format(id="ghost-position", authority="read", degrade="pass"), encoding="utf-8"
    )
    result = onboard.check()
    assert result["status"] == "FAIL"
    assert any(i["kind"] == "position_unregistered" for i in result["position_issues"])


def test_onboard_flags_bad_authority_and_degrade(tmp_path, monkeypatch, data_dir):
    _fake_repo(
        tmp_path,
        monkeypatch,
        {"nav-anomaly-review": CARD.format(id="nav-anomaly-review", authority="admin", degrade="retry")},
    )
    kinds = {i["kind"] for i in onboard.check()["position_issues"]}
    assert "position_bad_authority" in kinds
    assert "position_bad_degrade" in kinds


def test_onboard_flags_missing_fields_and_bad_id(tmp_path, monkeypatch, data_dir):
    _fake_repo(
        tmp_path,
        monkeypatch,
        # 文件名与 id 不一致，且 expert 为空
        {"nav-anomaly-review": "id: another-id\nname: 缺字段\nproject: investment-system\nstage: nav.x\nexpert: \"\"\nauthority: suggest\ndegrade: escalate\n"},
    )
    kinds = {i["kind"] for i in onboard.check()["position_issues"]}
    assert "position_id_mismatch" in kinds
    assert "position_incomplete" in kinds


def test_onboard_flags_unknown_expert_and_project(tmp_path, monkeypatch, data_dir):
    _fake_repo(
        tmp_path,
        monkeypatch,
        {
            "nav-anomaly-review": "id: nav-anomaly-review\nname: 岗位\nproject: no-such-project\nstage: nav.x\nexpert: no-such-expert\nauthority: suggest\ndegrade: escalate\n"
        },
    )
    kinds = {i["kind"] for i in onboard.check()["position_issues"]}
    assert "position_unknown_expert" in kinds
    assert "position_unknown_project" in kinds


def test_onboard_flags_project_without_credentials(tmp_path, monkeypatch, data_dir):
    """位子开了但项目没发工牌：调用会 401，比没开更误导人。"""
    _fake_repo(
        tmp_path,
        monkeypatch,
        {"nav-anomaly-review": CARD.format(id="nav-anomaly-review", authority="suggest", degrade="escalate")},
        provision="requesters:\n  - id: someone-else\n",
    )
    kinds = {i["kind"] for i in onboard.check()["position_issues"]}
    assert "position_unfunded" in kinds


# ---------- 现状 ----------


def test_real_repo_positions_are_registered(data_dir):
    result = onboard.check()
    assert result["status"] == "PASS", result
    assert result["position_issues"] == []
