"""在岗页：部长整行所需的聚合——人格、边界、五类资产、管理动作统计。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway_staff", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

SOP = "nav-audit@1.0.0"


@pytest.fixture
def client(data_dir, monkeypatch):
    async def fake_call(payload):
        return 200, {
            "status": "ok",
            "run_id": payload["run_id"],
            "expert": payload["expert"],
            "conclusion": "结论",
            "evidence": ["依据一"],
            "confidence": 0.7,
            "proposed_change": {},
            "usage": {"input_tokens": 5, "output_tokens": 5},
        }

    monkeypatch.setattr(gateway, "_call_expert", fake_call)
    with TestClient(gateway.app) as c:
        yield c


def test_expert_card_reads_persona_and_boundary(client):
    """人格与边界原来接口从没读过，现在要能取到。"""
    card = gateway._expert_card("redteam")
    assert card["persona"]["always_on"] is True
    assert "怀疑" in card["persona"]["body"]
    assert "不写调用方" in card["boundary"]

    light = gateway._expert_card("redteam", full=False)
    assert "persona" not in light  # 接入项目下拉不该背人格全文
    assert "boundary" in light


def test_assets_grouped_by_kind(client):
    a = gateway._assets_for("redteam")
    assert [x["id"] for x in a["skill"]] == ["variance-triage@1.0.0"]
    assert a["memory"][0]["id"] == "investment-system@1.0.0"
    assert a["memory"][0]["shared"] >= 2  # 共用人数随页面增删变化，只断言「多人共用」
    assert [x["id"] for x in a["tool"]] == ["read-context@1.0.0"]
    assert set(a) == {"skill", "memory", "sop", "tool"}


def test_nav_audit_reaches_each_expert_by_step(client):
    """nav-audit 的 used_by 是项目，只按 used_by 查会从三个人名下全漏。"""
    for expert, step in (("redteam", 1), ("senior-dev", 2), ("reviewer", 3)):
        sop = next(
            x
            for x in gateway._assets_for(expert)["sop"]
            if x["id"].startswith("nav-audit")
        )
        assert sop["via"] == "step"
        assert sop["step"] == step


def test_staff_payload_has_assets_and_flow(client):
    data = client.get("/api/projects/investment-system/staff").json()
    dept = next(d for d in data if d["dept"] == "gm")

    minister = dept["minister"]
    assert minister["role"] == "minister"
    assert "done" in minister["flow"]
    assert minister["managed"] == len(dept["experts"])  # 分管人数，部长不接任务时才有意义
    # 兼管部门随排班变：拿同一份数据反推，谁还兼管别处就该出现在 also_dept 里
    others = [
        d["dept"] for d in data if d["minister"]["id"] == minister["id"] and d["dept"] != "gm"
    ]
    assert sorted(minister["also_dept"]) == sorted(others)

    red = next(e for e in dept["experts"] if e["id"] == "redteam")
    assert set(red["assets"]) == {"skill", "memory", "sop", "tool"}
    assert red["boundary"]


def _run_step(client, run_id="flow-s1"):
    client.post(
        "/api/flows",
        json={
            "run_id": run_id,
            "project": "investment-system",
            "sop_id": SOP,
            "context": {"nav": 1.05, "baseline": 1.02},
            "operator": "Owner",
        },
    )
    client.post(
        f"/api/flows/{run_id}/dispatch",
        json={"step": 1, "expert": "redteam", "operator": "Owner"},
    )
    client.post(f"/api/flows/{run_id}/advance", json={"step": 1, "operator": "Owner"})


def test_flow_events_record_human_actions(client):
    """advance/close 的操作人原来只进审计不落库，现在要能统计。"""
    _run_step(client)
    stats = gateway.flows.operator_stats("investment-system")
    assert stats["Owner"]["dispatched"] == 1
    assert stats["Owner"]["judged"] == 1


def test_staff_flow_done_uses_expert_steps(client):
    """部长「裁决」必须是他自己做过的流程步数，不能拿人工操作数冒充。"""
    _run_step(client)
    data = client.get("/api/projects/investment-system/staff").json()
    dept = next(d for d in data if d["dept"] == "gm")

    red = next(e for e in dept["experts"] if e["id"] == "redteam")
    assert red["flow"]["done"] == 1  # 第 1 步他做完了

    minister = dept["minister"]
    assert minister["flow"]["done"] == 0  # reviewer 在第 3 步，还没轮到
    assert "manage" not in minister


def test_drawer_and_two_column_render_served(client):
    html = client.get("/").text
    assert 'id="drawer"' in html
    js = client.get("/app.js").text
    assert "ministerRow" in js and "showStaffDrawer" in js
    assert "memberCard" not in js  # 旧的七元素一行已经拆掉
    css = client.get("/styles.css").text
    assert ".minist" in css and ".mcards" in css
