"""闸门：频率、窗口次数、token 预算、重复指纹、连续失败熔断。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import yaml
from fastapi.testclient import TestClient

import api
import gate
import ledger

HEADERS = {"X-API-Key": "test-investment-key"}


def _limits(tmp_path, monkeypatch, spec: dict) -> None:
    path = tmp_path / "limits.yaml"
    path.write_text(yaml.safe_dump(spec, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(gate, "LIMITS_PATH", path)
    monkeypatch.setattr(gate, "_cache", {"stamp": None, "spec": {}})


def _body(run_id: str, **over: object) -> dict:
    base = {
        "run_id": run_id,
        "requester": "investment-system",
        "expert": "redteam",
        "question": "这笔调仓站得住吗？",
        "context": {"nav": "1.05"},
        "mode": "sync",
    }
    base.update(over)
    return base


def _client(data_dir) -> TestClient:
    ledger.init_db()
    api._gate = None
    api._run_locks = {}
    return TestClient(api.app)


def _seed(run_id: str, tokens: int, errors: bool = False) -> None:
    ledger.init_db()
    now = datetime.now(timezone.utc).isoformat()
    ledger.put_pending(
        run_id, "h", "redteam", now, requester="investment-system", project="investment-system"
    )
    if errors:
        ledger.put_error(run_id, "MODEL_ERROR", now)
    else:
        ledger.put_result(run_id, {"confidence": 0.7}, {"input_tokens": tokens, "output_tokens": 0}, now)


def test_default_limits_allow_normal_call(data_dir):
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=_body("g-ok"), headers=HEADERS)
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"


def test_call_rate_blocks_second_call(data_dir, tmp_path, monkeypatch):
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 1}})
    with _client(data_dir) as client:
        first = client.post("/investigate", json=_body("g-rate-1"), headers=HEADERS)
        second = client.post("/investigate", json=_body("g-rate-2"), headers=HEADERS)
    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "GATE_CALL_RATE"
    assert detail["retry_after_s"] > 0
    assert second.headers.get("Retry-After")


def test_token_budget_blocks_next_call(data_dir, tmp_path, monkeypatch):
    _limits(tmp_path, monkeypatch, {"defaults": {"max_tokens_per_day": 1}})
    _seed("g-budget-seed", 500)
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=_body("g-budget"), headers=HEADERS)
    assert resp.status_code == 429
    assert resp.json()["detail"]["code"] == "GATE_TOKEN_BUDGET"
    assert resp.json()["detail"]["usage"]["day"]["tokens"] >= 1


def test_soft_threshold_warns_but_allows(data_dir, tmp_path, monkeypatch):
    _limits(tmp_path, monkeypatch, {"defaults": {"max_tokens_per_day": 100, "soft_ratio": 0.5}})
    _seed("g-soft-seed", 60)
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=_body("g-soft"), headers=HEADERS)
    assert resp.status_code == 200, resp.text
    events = ledger.list_gate_events(limit=10)
    assert any(e["verdict"] == "soft" for e in events)


def test_repeat_fingerprint_blocks(data_dir, tmp_path, monkeypatch):
    _limits(
        tmp_path,
        monkeypatch,
        {"defaults": {"max_repeat_fingerprint": 2, "max_calls_per_minute": 0}},
    )
    with _client(data_dir) as client:
        for index in range(2):
            ok = client.post("/investigate", json=_body(f"g-rep-{index}"), headers=HEADERS)
            assert ok.status_code == 200, ok.text
        blocked = client.post("/investigate", json=_body("g-rep-2"), headers=HEADERS)
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "GATE_REPEAT"


def test_consecutive_errors_trip_breaker(data_dir, tmp_path, monkeypatch):
    _limits(
        tmp_path,
        monkeypatch,
        {"defaults": {"max_consecutive_errors": 2, "cooldown_s": 120}},
    )
    _seed("g-err-1", 0, errors=True)
    _seed("g-err-2", 0, errors=True)
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=_body("g-breaker"), headers=HEADERS)
        again = client.post("/investigate", json=_body("g-breaker-2"), headers=HEADERS)
    assert resp.status_code == 429
    assert resp.json()["detail"]["code"] == "GATE_BREAKER"
    assert resp.json()["detail"]["retry_after_s"] > 0
    assert again.status_code == 429
    remaining = gate.ledger.breaker_remaining("redteam", 120, datetime.now(timezone.utc))
    assert remaining > 0


def test_snapshot_reports_state(data_dir, tmp_path, monkeypatch):
    _limits(tmp_path, monkeypatch, {"defaults": {"max_tokens_per_day": 100, "soft_ratio": 0.5}})
    _seed("g-snap-seed", 80)
    snap = gate.snapshot("redteam", project="investment-system")
    assert snap["state"] == "soft"
    assert snap["limits"]["max_tokens_per_day"] == 100
    assert snap["usage"]["day"]["tokens"] >= 80


def test_scope_narrows_limits(tmp_path, monkeypatch):
    """命中 scope 时取更严的那条；0 表示不限，不参与比较。"""
    _limits(
        tmp_path,
        monkeypatch,
        {
            "defaults": {"max_tokens_per_day": 1000, "max_calls_per_minute": 60},
            "scopes": [
                {"match": {"expert": "redteam"}, "limits": {"max_tokens_per_day": 300}},
                {"match": {"project": "p1"}, "limits": {"max_tokens_per_day": 800, "max_calls_per_minute": 5}},
                {"match": {"expert": "redteam", "project": "p1"}, "limits": {"max_tokens_per_day": 0}},
            ],
        },
    )
    redteam = gate.effective_limits("redteam", "p1", "r1")
    assert redteam["max_tokens_per_day"] == 300
    assert redteam["max_calls_per_minute"] == 5
    other = gate.effective_limits("senior-dev", "p1", "r1")
    assert other["max_tokens_per_day"] == 800
    assert other["max_calls_per_minute"] == 5


def test_repo_limits_file_parses():
    """定义层那份文件必须能读、scopes 格式正确。"""
    spec = gate.load_limits()
    assert spec.get("defaults")
    for scope in spec.get("scopes") or []:
        assert set(scope.get("match") or {}).issubset({"expert", "project", "requester"})
        assert isinstance(scope.get("limits"), dict)


def test_fingerprint_ignores_run_id():
    a = gate.fingerprint("redteam", "同一问题", {"nav": "1.05"})
    b = gate.fingerprint("redteam", "同一问题", {"nav": "1.05"})
    c = gate.fingerprint("redteam", "同一问题", {"nav": "1.06"})
    assert a == b != c
