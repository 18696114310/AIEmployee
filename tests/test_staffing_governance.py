"""编制治理：三件曾经静默发生的事，现在必须被自检挡下来。

一、声明是空的、卡是满的——读 service.yaml 的人以为这个项目没有部门。
二、别的项目的专家坐进本项目的部长位——调用能进来，结论落到别人头上。
三、分配做完了、校验开关没开——不带岗位的调用照样挑人，分配等于白做。

这三条都不是"数据写错了"，而是自检没覆盖到，所以修数据之外还得有断言。
"""
from __future__ import annotations

from pathlib import Path

import onboard

SERVICE = """id: demo
name: 演示项目
departments: {depts}
status: active
"""

EXPERT = """---
id: {id}
kind: expert
name: {id}
version: 1.0.0
used_by: {used_by}
status: {status}
---
# {id}
"""

CARD = """project: demo
dept: {dept}
minister: {minister}
status: active
experts: {experts}
"""

POSITION = """id: demo-review
name: 演示岗位
project: demo
dept: rd
stage: demo.review
expert: {expert}
authority: read
degrade: pass
"""


def _repo(tmp_path, monkeypatch, *, depts="[rd]", card=None, experts=None, provision=None, position=True):
    """最小仓库：只放编制核对要读的那几个落点。"""
    root = tmp_path / "repo"
    project = root / "10-projects" / "demo"
    project.mkdir(parents=True)
    (project / "service.yaml").write_text(SERVICE.format(depts=depts), encoding="utf-8")

    for expert_id, used_by, status in experts or []:
        folder = root / "06-experts" / expert_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "expert.md").write_text(
            EXPERT.format(id=expert_id, used_by=used_by, status=status), encoding="utf-8"
        )

    staffing = root / "08-staffing" / "demo"
    staffing.mkdir(parents=True)
    (staffing / "rd.yaml").write_text(
        card or CARD.format(dept="rd", minister="alice", experts="[bob]"), encoding="utf-8"
    )

    pos_dir = root / "07-assets" / "positions"
    pos_dir.mkdir(parents=True)
    if position:
        (pos_dir / "demo-review.yaml").write_text(POSITION.format(expert="bob"), encoding="utf-8")

    provision_path = root / "provision.yaml"
    provision_path.write_text(
        provision
        or (
            "requesters:\n"
            "  - id: caller\n"
            "    allowed_experts: [alice, bob]\n"
            "    allowed_projects: [demo]\n"
            "    require_position: true\n"
        ),
        encoding="utf-8",
    )

    registry = root / "07-assets" / "registry" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    entries = (
        "  - id: demo-review\n    kind: position\n    path: 07-assets/positions/demo-review.yaml\n"
        if position
        else ""
    )
    registry.write_text(f"version: 1\nassets:\n{entries}", encoding="utf-8")

    monkeypatch.setattr(onboard, "REPO_ROOT", root)
    monkeypatch.setattr(onboard, "POSITIONS_DIR", pos_dir)
    monkeypatch.setattr(onboard, "PROVISION_PATH", provision_path)
    monkeypatch.setattr(onboard, "REGISTRY_PATH", registry)
    monkeypatch.setattr(onboard, "SCAN_DIRS", {})
    return root


BASE_EXPERTS = [("alice", "[demo]", "active"), ("bob", "[demo]", "active")]


def test_healthy_staffing_passes(tmp_path, monkeypatch, data_dir):
    _repo(tmp_path, monkeypatch, experts=BASE_EXPERTS)
    result = onboard.check()
    assert result["status"] == "PASS", result["staffing_issues"]
    assert result["staffing_issues"] == []


def test_flags_department_card_that_declaration_lost(tmp_path, monkeypatch, data_dir):
    """声明写 []，卡却挂在 rd 上：声明层与运行层各说各话。"""
    _repo(tmp_path, monkeypatch, depts="[]", experts=BASE_EXPERTS)
    kinds = {i["kind"] for i in onboard.check()["staffing_issues"]}
    assert "department_undeclared" in kinds


def test_flags_borrowed_minister_from_another_project(tmp_path, monkeypatch, data_dir):
    """部长是别的项目的专属员工：调用进得来，结论落到别人头上。"""
    _repo(
        tmp_path,
        monkeypatch,
        card=CARD.format(dept="rd", minister="outsider", experts="[]"),
        experts=BASE_EXPERTS + [("outsider", "[other-project]", "active")],
    )
    kinds = {i["kind"] for i in onboard.check()["staffing_issues"]}
    assert "roster_borrowed_expert" in kinds


def test_flags_seat_without_any_card(tmp_path, monkeypatch, data_dir):
    """名单上有人，但项目里没人给他发牌：坐上去也调不动，一调就是 403。"""
    _repo(
        tmp_path,
        monkeypatch,
        experts=BASE_EXPERTS + [("carol", "[]", "active")],
        card=CARD.format(dept="rd", minister="alice", experts="[bob, carol]"),
    )
    kinds = {i["kind"] for i in onboard.check()["staffing_issues"]}
    assert "roster_unfunded_expert" in kinds


def test_flags_switch_off_when_people_are_seated(tmp_path, monkeypatch, data_dir):
    """人坐在位上、岗位卡也开了，却不校验岗位：分工被绕过。"""
    _repo(
        tmp_path,
        monkeypatch,
        experts=BASE_EXPERTS,
        provision=(
            "requesters:\n"
            "  - id: caller\n"
            "    allowed_experts: [alice, bob]\n"
            "    allowed_projects: [demo]\n"
            "    require_position: false\n"
        ),
    )
    kinds = {i["kind"] for i in onboard.check()["staffing_issues"]}
    assert "position_switch_off" in kinds


def test_declared_gap_is_exempted_but_listed(tmp_path, monkeypatch, data_dir):
    """有书面理由的例外放过，但要列在豁免里，不能悄悄消失。"""
    _repo(
        tmp_path,
        monkeypatch,
        experts=BASE_EXPERTS,
        provision=(
            "requesters:\n"
            "  - id: caller\n"
            "    allowed_experts: [alice, bob]\n"
            "    allowed_projects: [demo]\n"
            "    require_position: false\n"
            '    position_gap: "存量调用方还没带岗位"\n'
        ),
    )
    result = onboard.check()
    assert result["status"] == "PASS"
    assert [e["kind"] for e in result["exemptions"]] == ["position_gap_declared"]


def test_retired_expert_is_warning_not_blocker(tmp_path, monkeypatch, data_dir):
    """退役专家能调但内容空壳：属于会烂掉的问题，记提醒不红灯。"""
    _repo(
        tmp_path,
        monkeypatch,
        experts=[("alice", "[demo]", "active"), ("bob", "[demo]", "retired")],
    )
    result = onboard.check()
    assert result["status"] == "PASS"
    assert any(w["kind"] == "roster_inactive_expert" for w in result["warnings"])


def test_real_repo_staffing_is_consistent(data_dir):
    """现状守卫：本仓自身必须通过编制核对。"""
    result = onboard.check()
    assert result["status"] == "PASS", result["staffing_issues"]


def test_flags_department_without_any_worker(tmp_path, monkeypatch, data_dir):
    """部门里只有部长：唯一的那个人被提成部长，没人做事。只提醒，不红灯。"""
    root = _repo(
        tmp_path,
        monkeypatch,
        depts="[rd, gm]",
        experts=BASE_EXPERTS,
        card=CARD.format(dept="rd", minister="alice", experts="[]"),
    )
    (root / "08-staffing" / "demo" / "gm.yaml").write_text(
        "project: demo\ndept: gm\nminister: bob\nstatus: active\nexperts: []\n", encoding="utf-8"
    )
    result = onboard.check()
    kinds = {w["kind"] for w in result["warnings"]}
    assert "department_minister_only" in kinds
    assert result["status"] == "PASS"


def test_flags_top_heavy_org(tmp_path, monkeypatch, data_dir):
    """两个部长一个专家：管人的比做事的多，是"每部都得有人当部长"填出来的。"""
    root = _repo(
        tmp_path,
        monkeypatch,
        experts=BASE_EXPERTS,
        card=CARD.format(dept="rd", minister="alice", experts="[bob]"),
    )
    (root / "08-staffing" / "demo" / "gm.yaml").write_text(
        "project: demo\ndept: gm\nminister: bob\nstatus: active\nexperts: []\n", encoding="utf-8"
    )
    result = onboard.check()
    assert any(w["kind"] == "org_top_heavy" for w in result["warnings"])


def test_flags_duplicated_declaration_file(tmp_path, monkeypatch, data_dir):
    """spec.yaml 是第二份编制声明，删掉它；有人加回来要能被看见。"""
    root = _repo(tmp_path, monkeypatch, experts=BASE_EXPERTS)
    (root / "10-projects" / "demo" / "spec.yaml").write_text(
        "project: demo\ndepartments:\n  - id: rd\n    minister: alice\n", encoding="utf-8"
    )
    result = onboard.check()
    assert any(w["kind"] == "declaration_duplicated" for w in result["warnings"])

