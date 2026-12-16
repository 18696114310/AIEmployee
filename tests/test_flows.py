"""人工编排流程台：建流程、派单、推进、结案，人掌控每一步。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway_flow", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

SOP = "nav-audit@1.0.0"


def fake_finding(payload):
    return 200, {
        "status": "ok",
        "run_id": payload["run_id"],
        "expert": payload["expert"],
        "conclusion": f"结论-{payload['expert']}",
        "evidence": ["依据一"],
        "confidence": 0.8,
        "proposed_change": {},
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


@pytest.fixture
def client(data_dir, monkeypatch):
    async def fake_call(payload):
        return fake_finding(payload)

    monkeypatch.setattr(gateway, "_call_expert", fake_call)
    with TestClient(gateway.app) as c:
        yield c


def new_flow(client, run_id="flow-t1"):
    return client.post("/api/flows", json={
        "run_id": run_id,
        "project": "investment-system",
        "sop_id": SOP,
        "context": {"nav": 1.05, "baseline": 1.02},
        "operator": "Owner",
    })


def test_sops_menu(client):
    data = client.get("/api/sops").json()
    sop = next((s for s in data if s["id"] == SOP), None)
    assert sop is not None
    assert [s["step"] for s in sop["steps"]] == [1, 2, 3]
    assert sop["steps"][0]["expert"] == "redteam"
    assert sop["steps"][1]["input_from"] == 1


def test_create_flow_only_first_step_ready(client):
    resp = new_flow(client)
    assert resp.status_code == 200
    flow = resp.json()
    assert flow["status"] == "in_progress"
    assert [s["status"] for s in flow["steps"]] == ["ready", "waiting", "waiting"]
    assert "1.05" in flow["steps"][0]["question"]


def test_create_flow_rejects_bad_sop_and_conflict(client):
    bad = client.post("/api/flows", json={"run_id": "x", "sop_id": "not-exist"})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "SOP_NOT_FOUND"
    new_flow(client)
    dup = new_flow(client)
    assert dup.status_code == 400
    assert dup.json()["detail"]["code"] == "RUN_ID_CONFLICT"


def test_dispatch_advance_close_full_flow(client):
    new_flow(client)

    # 第 1 步派单：结论写回，operator 留痕
    d1 = client.post("/api/flows/flow-t1/dispatch", json={"step": 1, "expert": "redteam", "operator": "Owner"}).json()
    step1 = next(s for s in d1["steps"] if s["step"] == 1)
    assert step1["status"] == "done"
    assert step1["finding"]["conclusion"] == "结论-redteam"
    assert step1["operator"] == "Owner"
    assert d1["steps"][1]["status"] == "waiting"

    # 未推进就派第 2 步 -> 拒绝
    denied = client.post("/api/flows/flow-t1/dispatch", json={"step": 2, "expert": "senior-dev"})
    assert denied.status_code == 400
    assert denied.json()["detail"]["code"] == "STEP_NOT_READY"

    # 推进 -> 第 2 步解锁
    adv = client.post("/api/flows/flow-t1/advance", json={"step": 1, "operator": "Owner"}).json()
    assert adv["status"] == "advanced"
    assert adv["current_step"] == 2
    flow = client.get("/api/flows/flow-t1").json()
    assert [s["status"] for s in flow["steps"]] == ["done", "ready", "waiting"]

    # 重复派第 1 步 -> 409
    dup = client.post("/api/flows/flow-t1/dispatch", json={"step": 1, "expert": "redteam"})
    assert dup.status_code == 409

    # 第 2、3 步
    client.post("/api/flows/flow-t1/dispatch", json={"step": 2, "expert": "senior-dev", "operator": "Owner"})
    client.post("/api/flows/flow-t1/advance", json={"step": 2, "operator": "Owner"})
    client.post("/api/flows/flow-t1/dispatch", json={"step": 3, "expert": "reviewer", "operator": "Owner"})
    done = client.post("/api/flows/flow-t1/advance", json={"step": 3, "operator": "Owner"}).json()
    assert done["status"] == "done"

    flow = client.get("/api/flows/flow-t1").json()
    assert flow["status"] == "done"
    assert [s["status"] for s in flow["steps"]] == ["done"] * 3
    assert len(flow["events"]) >= 4


def test_upstream_contains_previous_finding(client):
    new_flow(client)
    client.post("/api/flows/flow-t1/dispatch", json={"step": 1, "expert": "redteam"})
    client.post("/api/flows/flow-t1/advance", json={"step": 1})
    # 派第 2 步时，捕获请求体里的 upstream
    seen = {}

    async def capture(payload):
        seen["context"] = payload["context"]
        return fake_finding(payload)

    gateway._call_expert = capture
    client.post("/api/flows/flow-t1/dispatch", json={"step": 2, "expert": "senior-dev"})
    upstream = seen["context"]["upstream"]
    assert upstream["conclusion"] == "结论-redteam"


def test_project_flows_list(client):
    new_flow(client, "flow-list-1")
    data = client.get("/api/projects/investment-system/flows").json()
    assert any(f["run_id"] == "flow-list-1" for f in data)


def test_close_flow_early(client):
    new_flow(client)
    done = client.post("/api/flows/flow-t1/close", json={"operator": "Owner"}).json()
    assert done["status"] == "done"
    flow = client.get("/api/flows/flow-t1").json()
    assert flow["status"] == "done"
    assert flow["steps"][0]["status"] == "ready"
    # 结案必须在留痕里看得见，否则界面上像是没结束
    close_events = [e for e in flow["events"] if e["kind"] == "close"]
    assert len(close_events) == 1
    assert close_events[0]["label"] == "结案"
    assert close_events[0]["operator"] == "Owner"


def test_retry_uses_new_attempt_and_invalidates_downstream(client, monkeypatch):
    new_flow(client, "flow-retry")
    seen = []

    async def capture(payload):
        seen.append(payload)
        return fake_finding(payload)

    monkeypatch.setattr(gateway, "_call_expert", capture)
    client.post("/api/flows/flow-retry/dispatch", json={"step": 1, "expert": "redteam", "operator": "Owner"})
    client.post("/api/flows/flow-retry/advance", json={"step": 1, "operator": "Owner"})
    client.post("/api/flows/flow-retry/dispatch", json={"step": 2, "expert": "senior-dev", "operator": "Owner"})
    client.post("/api/flows/flow-retry/advance", json={"step": 2, "operator": "Owner"})
    client.post("/api/flows/flow-retry/dispatch", json={"step": 3, "expert": "reviewer", "operator": "Owner"})
    assert [p["run_id"] for p in seen] == [
        "flow-retry-s1", "flow-retry-s2", "flow-retry-s3",
    ]

    # 重试第 2 步：清掉第 2、3 步结论，第 2 步退回待派，后续步骤重新等待。
    reset = client.post(
        "/api/flows/flow-retry/rollback",
        json={"step": 2, "operator": "Owner", "action": "retry"},
    )
    assert reset.status_code == 200
    flow = reset.json()
    assert flow["status"] == "in_progress"
    assert flow["current_step"] == 2
    assert [s["status"] for s in flow["steps"]] == ["done", "ready", "waiting"]
    assert flow["steps"][1].get("finding") is None
    assert flow["steps"][2].get("finding") is None

    # 再次派单第 2 步：请求编号带 -a2，避开专家账本对旧请求的缓存。
    retried = client.post(
        "/api/flows/flow-retry/dispatch",
        json={"step": 2, "expert": "senior-dev", "operator": "Owner"},
    )
    assert retried.status_code == 200
    assert seen[-1]["run_id"] == "flow-retry-s2-a2"
    assert [e["kind"] for e in retried.json()["events"] if e["step"] == 2][-2:] == ["retry", "dispatch"]


def test_rollback_reopens_closed_flow(client):
    new_flow(client, "flow-rollback")
    client.post("/api/flows/flow-rollback/dispatch", json={"step": 1, "expert": "redteam"})
    client.post("/api/flows/flow-rollback/close", json={"operator": "Owner"})
    resp = client.post(
        "/api/flows/flow-rollback/rollback",
        json={"step": 1, "operator": "Owner", "action": "rollback"},
    )
    assert resp.status_code == 200
    flow = resp.json()
    assert flow["status"] == "in_progress"
    assert flow["current_step"] == 1
    assert [s["status"] for s in flow["steps"]] == ["ready", "waiting", "waiting"]
    assert flow["steps"][0].get("finding") is None
    assert any(e["kind"] == "rollback" and e["label"] == "回退" for e in flow["events"])

    # 非 done/skipped 步骤不能回退
    again = client.post(
        "/api/flows/flow-rollback/rollback",
        json={"step": 1, "operator": "Owner"},
    )
    assert again.status_code == 400
    assert again.json()["detail"]["code"] == "STEP_NOT_DONE"


def test_skip_step_and_reopen(client):
    new_flow(client, "flow-skip")
    r1 = client.post("/api/flows/flow-skip/skip", json={"step": 1, "operator": "Owner"})
    assert r1.status_code == 200
    f1 = r1.json()
    assert f1["steps"][0]["status"] == "skipped"
    assert f1["steps"][1]["status"] == "ready"
    assert f1["current_step"] == 2

    r2 = client.post("/api/flows/flow-skip/skip", json={"step": 2, "operator": "Owner"})
    assert r2.status_code == 200
    r3 = client.post("/api/flows/flow-skip/skip", json={"step": 3, "operator": "Owner"})
    assert r3.status_code == 200
    f3 = r3.json()
    assert f3["status"] == "done"
    assert [s["status"] for s in f3["steps"]] == ["skipped", "skipped", "skipped"]
    assert any(e["kind"] == "skip" and e["label"] == "跳过" for e in f3["events"])

    # 重新打开后保留跳过状态，可继续操作
    rp = client.post("/api/flows/flow-skip/reopen", json={"operator": "Owner"})
    assert rp.status_code == 200
    reopened = rp.json()
    assert reopened["status"] == "in_progress"
    assert [s["status"] for s in reopened["steps"]] == ["skipped", "skipped", "skipped"]
    assert any(e["kind"] == "reopen" and e["label"] == "重新打开" for e in reopened["events"])


def test_dispatch_rejects_no_model_expert(client, tmp_path, monkeypatch):
    """标了「不使用模型」的专家不接派单：前端隐藏之外，后端也要挡。"""
    experts = tmp_path / "experts"
    nobody = experts / "nobody"
    nobody.mkdir(parents=True)
    (nobody / "expert.md").write_text(
        "---\nid: nobody\nkind: expert\nname: 不接派单的人\nmodel: none\n---\n\n# 不接派单的人\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gateway.flows, "EXPERTS_DIR", experts)

    new_flow(client)
    denied = client.post(
        "/api/flows/flow-t1/dispatch", json={"step": 1, "expert": "nobody", "operator": "Owner"}
    )
    assert denied.status_code == 400
    assert denied.json()["detail"]["code"] == "EXPERT_NO_MODEL"
    # 被拒后步骤仍是 ready，没被误改成 done
    flow = client.get("/api/flows/flow-t1").json()
    assert next(s for s in flow["steps"] if s["step"] == 1)["status"] == "ready"
