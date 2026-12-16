"""岗位卡与 /investigate 的岗位字段：加载、校验、模板渲染、账本记账。

这一组测的都是"不带岗位的老调用方不受影响"与"带岗位的必须被核"两件事。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import api
import ledger
import positions

HEADERS = {"X-API-Key": "test-investment-key"}
BASE = {
    "run_id": "pos-run-1",
    "requester": "investment-system",
    "expert": "redteam",
    "question": "",
    "position": "nav-anomaly-review",
    "stage": "nav.anomaly_review",
    "context": {
        "payload": {"nav": "1.0213", "baseline": "1.0000", "deviation": "2.13%"},
        "refs": ["对账批次:2026-12-11"],
    },
    "mode": "sync",
}


def _client() -> TestClient:
    ledger.init_db()
    return TestClient(api.app)


# ---------- 卡本身 ----------


def test_positions_are_loadable():
    ids = [item["id"] for item in positions.summary()]
    assert "nav-anomaly-review" in ids
    assert "daily-close-review" in ids


def test_stage_matching():
    assert positions.stage_matches("nav.anomaly_review", "nav.anomaly_review")
    assert positions.stage_matches("nav.*", "nav.daily_close")
    assert not positions.stage_matches("nav.*", "order.pre_check")
    assert not positions.stage_matches("", "nav.anomaly_review")


def test_render_keeps_missing_fields():
    """缺字段只该降质量，不该报错：占位原样留着，人一眼能看出缺什么。"""
    text = positions.render("净值 {payload.nav}，基线 {payload.baseline}", {"payload": {"nav": "1.02"}})
    assert "1.02" in text
    assert "{payload.baseline}" in text


# ---------- HTTP 层 ----------


def test_template_renders_question_when_absent(data_dir, monkeypatch):
    """业务不传 question 时，问法由岗位卡渲染，调用方不必持有 prompt。"""
    captured = {}
    real_invoke = api.invoke_model

    async def spy(system, tools, question, context, budget, model_id=None):
        captured["question"] = question
        return await real_invoke(system, tools, question, context, budget, model_id=model_id)

    monkeypatch.setattr(api, "invoke_model", spy)
    with _client() as client:
        resp = client.post("/investigate", json=BASE, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "1.0213" in captured["question"]
    assert "2.13%" in captured["question"]
    assert body["status"] == "ok"
    assert resp.headers["X-Run-Id"] == "pos-run-1"


def test_position_and_stage_land_in_ledger(data_dir):
    with _client() as client:
        client.post("/investigate", json=BASE, headers=HEADERS)
    record = ledger.get("pos-run-1")
    assert record["position"] == "nav-anomaly-review"
    assert record["stage"] == "nav.anomaly_review"


def test_unknown_position_rejected(data_dir):
    body = {**BASE, "run_id": "pos-run-2", "position": "no-such-position"}
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "POSITION_UNKNOWN"


def test_stage_outside_position_rejected(data_dir):
    body = {**BASE, "run_id": "pos-run-3", "stage": "order.pre_check"}
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "STAGE_NOT_ALLOWED"


def test_expert_must_match_position(data_dir):
    body = {**BASE, "run_id": "pos-run-4", "expert": "senior-dev"}
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "POSITION_EXPERT_MISMATCH"


def test_stage_without_position_rejected(data_dir):
    body = {**BASE, "run_id": "pos-run-5", "position": ""}
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "POSITION_REQUIRED"


def test_old_style_request_still_works(data_dir):
    """回归：不带 position/stage 的老请求一个字都不用改。"""
    body = {
        "run_id": "old-run-1",
        "requester": "investment-system",
        "expert": "redteam",
        "question": "这笔调仓的收益率结论站得住吗？",
        "context": {"nav": "1.05"},
    }
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
        again = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    assert again.status_code == 200
    assert resp.json() == again.json()
    assert ledger.get("old-run-1")["position"] == ""


def test_positions_endpoints(data_dir):
    with _client() as client:
        listing = client.get("/positions").json()
        card = client.get("/positions/nav-anomaly-review").json()
        missing = client.get("/positions/nope")
    assert any(item["id"] == "nav-anomaly-review" for item in listing["positions"])
    # 列表不带问法，详情带：问法属于本仓定义，没必要广播。
    assert "question_template" not in listing["positions"][0]
    assert "question_template" in card
    assert card["authority"] == "suggest"
    assert missing.status_code == 404


def test_health_exposes_positions_and_experts(data_dir):
    with _client() as client:
        body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["db"] == "ok"
    assert "nav-anomaly-review" in body["positions"]
    assert "redteam" in body["experts"]


def test_question_template_can_be_overridden(data_dir, monkeypatch):
    """业务给了问题就用业务的：模板是默认值，不是强制。"""
    captured = {}
    real_invoke = api.invoke_model

    async def spy(system, tools, question, context, budget, model_id=None):
        captured["question"] = question
        return await real_invoke(system, tools, question, context, budget, model_id=model_id)

    monkeypatch.setattr(api, "invoke_model", spy)
    body = {**BASE, "run_id": "pos-run-6", "question": "我就要问自己的问题"}
    with _client() as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    assert captured["question"] == "我就要问自己的问题"
