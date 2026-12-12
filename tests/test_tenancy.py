"""P0/P1/P3/P4：跨项目接入后的隔离、归属、失败留痕与复核入口。

这些断言针对的是"没有工位的调用"：外部项目直连专家服务时，
归属靠岗位卡与在岗卡，隔离靠调用方身份，不靠会话。
"""
from __future__ import annotations

import assembler
import api
import ledger
import staffing
from fastapi.testclient import TestClient

INVEST = {"X-API-Key": "test-investment-key"}
WEB = {"X-API-Key": "test-web-key"}

BASE = {
    "run_id": "tenant-1",
    "requester": "investment-system",
    "expert": "redteam",
    "question": "这笔调仓的收益率结论站得住吗？",
    "context": {"nav": "1.05"},
    "mode": "sync",
}

GOOD = (
    {"conclusion": "证据不足", "evidence": ["只有一条"], "confidence": 0.3, "proposed_change": {}},
    {"input_tokens": 12, "output_tokens": 8},
)

# internal-web 是中间调用方：替投资系统发请求，自己不带岗位就进不来。
MIDDLE = {
    "run_id": "tenant-1",
    "requester": "internal-web",
    "project": "investment-system",
    "expert": "redteam",
    "position": "nav-anomaly-review",
    "stage": "nav.anomaly_review",
    "question": "",
    "context": {
        "payload": {"nav": "1.02", "baseline": "1.00", "deviation": "0.02"},
        "task": {"stage": "nav.anomaly_review"},
    },
    "mode": "sync",
}


def _client(data_dir):
    ledger.init_db()
    return TestClient(api.app)


def test_result_requires_key_and_stays_within_tenant(data_dir):
    """结论不是公共读物：没钥匙 401，别人的钥匙 404。"""
    with _client(data_dir) as client:
        assert client.post("/investigate", json=BASE, headers=INVEST).status_code == 200
        assert client.get("/investigate/tenant-1").status_code == 401
        assert client.get("/investigate/tenant-1", headers=WEB).status_code == 404
        own = client.get("/investigate/tenant-1", headers=INVEST)
    assert own.status_code == 200
    assert own.json()["run_id"] == "tenant-1"


def test_same_run_id_does_not_collide_across_requesters(data_dir):
    """两个项目都用 tenant-1 这种单号，各记各的，谁也不顶掉谁。"""
    with _client(data_dir) as client:
        first = client.post("/investigate", json=BASE, headers=INVEST)
        second = client.post("/investigate", json=MIDDLE, headers=WEB)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert ledger.get("tenant-1", "investment-system")["status"] == "ok"
    assert ledger.get("tenant-1", "internal-web")["status"] == "ok"


def test_invalid_finding_is_recorded_not_left_pending(data_dir, monkeypatch):
    async def bad(system, tools, question, context, budget, model_id=None):
        return (
            {"conclusion": "x", "evidence": [], "confidence": 1.5, "proposed_change": {}},
            {"input_tokens": 1, "output_tokens": 1},
        )

    monkeypatch.setattr(api, "invoke_model", bad)
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=BASE, headers=INVEST)
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "CONFIDENCE_OUT_OF_RANGE"
        poll = client.get("/investigate/tenant-1", headers=INVEST)
    assert poll.status_code == 200
    assert poll.json()["status"] == "error"
    assert ledger.get("tenant-1", "investment-system")["status"] == "error"


def test_expert_outside_project_roster_is_rejected(data_dir, monkeypatch):
    """编制是一道门：不在这个项目里的人，点名也借不到。"""
    monkeypatch.setattr(staffing, "roster", lambda project: {"senior-dev"})
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=BASE, headers=INVEST)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "EXPERT_NOT_IN_STAFFING"


def test_middle_caller_must_carry_position(data_dir):
    """internal-web 在灰度里已经是"必须带岗位"，老式裸调进不来。"""
    body = {**BASE, "requester": "internal-web", "project": "investment-system"}
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=body, headers=WEB)
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "POSITION_REQUIRED"


def test_assembler_only_injects_own_assets():
    """装配按归属走：不在 used_by、也不在步骤表里的人，拿不到那份知识。"""
    system, _ = assembler.assemble("data-researcher", "净值异常，先分诊", "investment-system")
    assert "净值异常排查" not in system
    assert "调研流程" not in system


def test_low_confidence_opens_review_task(data_dir, monkeypatch):
    async def low(system, tools, question, context, budget, model_id=None):
        return GOOD

    monkeypatch.setattr(api, "invoke_model", low)
    body = {
        **BASE,
        "run_id": "review-1",
        "position": "nav-anomaly-review",
        "stage": "nav.anomaly_review",
        "question": "这是真异常还是取数口径问题？",
    }
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=body, headers=INVEST)
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["review_task_id"]
    assert task_id

    queue = api._load_task_queue()
    queue.init_db()
    task = queue.get_task(task_id)
    assert task is not None
    assert task["status"] == "review_pending"
    assert task["severity"] == "major"


def test_budget_is_handed_to_the_model(data_dir, monkeypatch):
    """预算不能只记账：没有传给模型，等于没有上限。"""
    seen: dict[str, object] = {}

    async def capture(system, tools, question, context, budget, model_id=None):
        seen.update(budget)
        return GOOD

    monkeypatch.setattr(api, "invoke_model", capture)
    with _client(data_dir) as client:
        client.post("/investigate", json=BASE, headers=INVEST)
    assert seen["max_tokens"] == 4000
