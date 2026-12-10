"""闸门规则化：规则从 yaml 读、逐条求值、能停用、能按历史用量重放。"""
from __future__ import annotations

from datetime import datetime, timezone

import yaml
from fastapi.testclient import TestClient

import api
import gate
import ledger

HEADERS = {"X-API-Key": "test-investment-key"}

CALL_RULES = [
    {
        "id": "call_rate_minute",
        "code": "GATE_CALL_RATE",
        "desc": "每分钟调用次数到顶",
        "metric": "calls",
        "window": "1m",
        "op": "gte",
        "threshold_ref": "max_calls_per_minute",
        "verdict": "hard",
        "retry": "window",
        "enabled": True,
    },
    {
        "id": "min_interval",
        "code": "GATE_MIN_INTERVAL",
        "desc": "两次派单太近",
        "metric": "elapsed_since_last",
        "op": "lt",
        "threshold_ref": "min_interval_s",
        "verdict": "hard",
        "retry": "gap",
        "enabled": True,
    },
]


def _limits(tmp_path, monkeypatch, spec: dict) -> None:
    path = tmp_path / "limits.yaml"
    path.write_text(yaml.safe_dump(spec, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(gate, "LIMITS_PATH", path)
    monkeypatch.setattr(gate, "_cache", {"stamp": None, "spec": {}})


def _gates(tmp_path, monkeypatch, rules, enabled: bool = True) -> None:
    path = tmp_path / "gates.yaml"
    path.write_text(
        yaml.safe_dump({"version": 2, "enabled": enabled, "rules": rules}, allow_unicode=True),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "GATES_PATH", path)
    monkeypatch.setattr(gate, "_gates_cache", {"stamp": None, "spec": {}})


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


def _seed(run_id: str, tokens: int = 10, fingerprint: str = "") -> None:
    ledger.init_db()
    now = datetime.now(timezone.utc).isoformat()
    ledger.put_pending(
        run_id,
        "h",
        "redteam",
        now,
        requester="investment-system",
        project="investment-system",
        fingerprint=fingerprint,
    )
    ledger.put_result(
        run_id, {"confidence": 0.7}, {"input_tokens": tokens, "output_tokens": 0}, now
    )


def test_repo_gates_file_is_valid():
    """仓库那份定义层文件必须能解析，且每条规则都在枚举内。"""
    spec = gate.load_gates()
    assert spec["rules"], "规则表不能为空"
    result = gate.validate_rules(spec["rules"])
    assert result["ok"], result["errors"]
    for rule in spec["rules"]:
        assert rule["metric"] in gate.METRICS
        assert rule["op"] in gate.OPS
        assert rule["verdict"] in gate.VERDICTS


def test_blocked_call_carries_rule_id(data_dir, tmp_path, monkeypatch):
    """被拦时要说清是哪条规则、当前值和阈值，不能只给一个错误码。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 1}})
    _gates(tmp_path, monkeypatch, CALL_RULES)
    ledger.init_db()
    api._gate = None
    api._run_locks = {}
    with TestClient(api.app) as client:
        first = client.post("/investigate", json=_body("rule-1"), headers=HEADERS)
        second = client.post("/investigate", json=_body("rule-2"), headers=HEADERS)
    assert first.status_code == 200, first.text
    assert second.status_code == 429, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "GATE_CALL_RATE"
    assert detail["rule_id"] == "call_rate_minute"
    assert detail["value"] == 1
    assert detail["threshold"] == 1
    assert detail["why"]


def test_disabled_rule_stops_blocking(data_dir, tmp_path, monkeypatch):
    """同一条规则关掉之后，同样的请求要能过。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 1}})
    off = [{**CALL_RULES[0], "enabled": False}]
    _gates(tmp_path, monkeypatch, off)
    ledger.init_db()
    api._gate = None
    api._run_locks = {}
    with TestClient(api.app) as client:
        first = client.post("/investigate", json=_body("off-1"), headers=HEADERS)
        second = client.post("/investigate", json=_body("off-2"), headers=HEADERS)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text


def test_global_switch_off_skips_all_rules(data_dir, tmp_path, monkeypatch):
    """总闸关掉时规则一条都不生效。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 1}})
    _gates(tmp_path, monkeypatch, CALL_RULES, enabled=False)
    ledger.init_db()
    api._gate = None
    api._run_locks = {}
    with TestClient(api.app) as client:
        for index in range(2):
            resp = client.post("/investigate", json=_body(f"global-{index}"), headers=HEADERS)
            assert resp.status_code == 200, resp.text
    assert gate.rules(enabled_only=True) == []


def test_zero_threshold_shows_as_open(data_dir, tmp_path, monkeypatch):
    """阈值 0 表示不限，规则表里显示「未设阈值」，不参与拦截。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"min_interval_s": 0}})
    _gates(tmp_path, monkeypatch, CALL_RULES)
    views = gate.rule_view("redteam", "investment-system", "investment-system")
    row = next(v for v in views if v["id"] == "min_interval")
    assert row["state"] == "open"
    assert row["threshold_text"] == "不限"


def test_rule_view_marks_hit(data_dir, tmp_path, monkeypatch):
    """用量超过阈值时，规则表那一条要标成命中。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 1}})
    _gates(tmp_path, monkeypatch, CALL_RULES)
    _seed("view-1")
    _seed("view-2")
    views = gate.rule_view("redteam", "investment-system", "investment-system")
    row = next(v for v in views if v["id"] == "call_rate_minute")
    assert row["state"] == "hit"
    assert row["value"] >= 1
    assert row["expr"] == "calls_1m >= 1"


def test_validate_rejects_unknown_metric(tmp_path, monkeypatch):
    bad = [{"id": "x", "metric": "magic", "op": "gte", "threshold": 1, "verdict": "hard"}]
    result = gate.validate_rules(bad)
    assert result["ok"] is False
    assert any("metric" in item for item in result["errors"])


def test_validate_rejects_missing_threshold():
    bad = [{"id": "x", "metric": "calls", "op": "gte", "verdict": "hard"}]
    result = gate.validate_rules(bad)
    assert result["ok"] is False
    assert any("threshold" in item for item in result["errors"])


def test_render_roundtrip_keeps_rules():
    """写回 yaml 再解析，规则顺序与关键字段不变，且 version 只出现一次。"""
    original = gate.load_gates()["rules"]
    text = gate.render_rules_yaml(original)
    assert text.count("version:") == 1
    parsed = yaml.safe_load(text)
    assert [r["id"] for r in parsed["rules"]] == [r["id"] for r in original]
    for before, after in zip(original, parsed["rules"]):
        assert before["metric"] == after["metric"]
        assert before["verdict"] == after["verdict"]
        assert before.get("threshold_ref") == after.get("threshold_ref")


def test_simulate_reports_blocked_delta(data_dir, tmp_path, monkeypatch):
    """按历史重放：收紧每分钟次数后，草案要比现状多拦。"""
    live = {"defaults": {"max_calls_per_minute": 60, "max_repeat_fingerprint": 0}}
    draft = {"defaults": {"max_calls_per_minute": 1, "max_repeat_fingerprint": 0}}
    _gates(tmp_path, monkeypatch, CALL_RULES)
    for index in range(3):
        _seed(f"sim-{index}", fingerprint=f"fp-{index}")
    result = gate.simulate(CALL_RULES, draft, hours=24)
    assert result["samples"] >= 3
    assert result["draft"]["blocked"] >= 2
    assert result["delta_blocked"] >= 1
    assert result["draft"]["by_rule"].get("call_rate_minute", 0) >= 2
    assert "breaker_cooldown" in result["skipped_rules"] or result["skipped_rules"] == []


def test_simulate_baseline_uses_live_limits(data_dir, tmp_path, monkeypatch):
    """基线走仓库里的阈值，不能被草案的 limits 污染。"""
    _limits(tmp_path, monkeypatch, {"defaults": {"max_calls_per_minute": 60}})
    _gates(tmp_path, monkeypatch, CALL_RULES)
    for index in range(2):
        _seed(f"base-{index}", fingerprint=f"fp-{index}")
    result = gate.simulate(CALL_RULES, {"defaults": {"max_calls_per_minute": 1}}, hours=24)
    assert result["baseline"]["blocked"] == 0
    assert result["draft"]["blocked"] >= 1
