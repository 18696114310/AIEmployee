"""SDK：规则求值、Decision 合成、降级、超时补查，以及一条真 HTTP 的端到端链路。

上半段用桩传输，专测"规则算得对不对、错了怎么退"；下半段起一个真的 uvicorn，
只证明一件事——这套东西拆掉测试桩也能在网络上跑通。
"""
from __future__ import annotations

import socket
import sys
import threading
import time as _time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SDK_PATH = str(ROOT / "07-assets" / "sdk" / "python")
if SDK_PATH not in sys.path:
    sys.path.insert(0, SDK_PATH)

import aiemployee_sdk as sdk
from aiemployee_sdk import client as client_mod
from aiemployee_sdk import rules

HEADERS = {"X-API-Key": "test-investment-key"}


# ---------- 桩 ----------


class StubTransport:
    """按顺序吐预设响应，顺带记下每次调用，验证路径与请求体。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, str, dict]] = []

    def call(self, method, path, payload=None, *, timeout=None):
        self.calls.append((method, path, payload))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _card(**over):
    base = {
        "id": "nav-anomaly-review",
        "name": "净值异常复核",
        "stage": "nav.anomaly_review",
        "expert": "redteam",
        "authority": "suggest",
        "degrade": "escalate",
        "question_template": "净值 {payload.nav} 是否异常？",
        "verdict_rules": {
            "block": {"all": [{"field": "proposed_change.executed", "op": "eq", "value": True}]},
            "review": {"any": [{"field": "confidence", "op": "lt", "value": 0.6}]},
        },
        "acceptance": ["结论落到三者之一"],
        "budget": {"max_tokens": 4000, "timeout_s": 5},
    }
    base.update(over)
    return base


def _finding(**over):
    base = {
        "run_id": "nav-anomaly-review-x",
        "expert": "redteam",
        "conclusion": "是真异常，估值口径没问题",
        "evidence": ["对账批次:2026-12-11"],
        "confidence": 0.72,
        "proposed_change": {"action": "补充基线与目标后再评估", "executed": False},
        "usage": {"input_tokens": 10, "output_tokens": 20},
        "status": "ok",
    }
    base.update(over)
    return base


def _client(responses, **kwargs):
    return sdk.Client(
        requester="investment-system",
        api_key="k",
        transport=StubTransport(responses),
        **kwargs,
    )


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """重试的退避在测试里不该真的等。"""
    monkeypatch.setattr(client_mod.time, "sleep", lambda _s: None)


# ---------- 规则 ----------


def test_rules_all_and_any():
    rules_spec = {
        "block": {"all": [{"field": "a", "op": "gte", "value": 1}, {"field": "b", "op": "eq", "value": "x"}]},
        "review": {"any": [{"field": "c", "op": "lt", "value": 0.5}]},
    }
    assert rules.verdict_for(rules_spec, {"a": 1, "b": "x", "c": 0.9})[0] == "block"
    assert rules.verdict_for(rules_spec, {"a": 1, "b": "y", "c": 0.3})[0] == "review"
    assert rules.verdict_for(rules_spec, {"a": 0, "b": "y", "c": 0.9})[0] == "pass"


def test_rules_missing_field_never_matches():
    """规则写漏字段只该少拦，不该误拦——宁可漏报不可误报。"""
    assert rules.verdict_for({"review": {"all": [{"field": "ghost.value", "op": "gt", "value": 1}]}}, {})[0] == "pass"


def test_rules_numeric_string_coercion():
    assert rules.compare("gte", "0.8", 0.8) is True
    assert rules.compare("lt", 0.72, "0.6") is False


def test_rules_empty_rules_pass():
    assert rules.verdict_for({}, {"confidence": 0.1})[0] == "pass"


# ---------- attach / Decision ----------


def test_attach_passes_when_no_rule_hits():
    transport = StubTransport([_card(), _finding()])
    client = _client([])
    client.transport = transport
    with client.attach("nav-anomaly-review", payload={"nav": "1.0213"}) as gate:
        decision = gate.check()
    assert decision.verdict == "pass"
    assert decision.degraded is False
    assert decision.blocked is False
    assert decision.position == "nav-anomaly-review"
    assert decision.finding.confidence == 0.72


def test_attach_blocks_when_ai_claims_execution():
    transport = StubTransport([_card(), _finding(proposed_change={"action": "改数据库", "executed": True})])
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check(payload={"nav": "1.02"})
    assert decision.verdict == "block"
    assert "executed" in decision.rule


def test_attach_reviews_when_low_confidence():
    transport = StubTransport([_card(), _finding(confidence=0.41)])
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check(payload={"nav": "1.02"})
    assert decision.verdict == "review"
    assert decision.needs_human is True


def test_attach_sends_position_and_stage():
    transport = StubTransport([_card(), _finding()])
    client = _client([])
    client.transport = transport
    client.attach("nav-anomaly-review").check(payload={"nav": "1.02"})
    post = transport.calls[1]
    assert post[0] == "POST" and post[1] == "/investigate"
    body = post[2]
    assert body["position"] == "nav-anomaly-review"
    assert body["stage"] == "nav.anomaly_review"
    assert body["expert"] == "redteam"
    assert body["question"] == ""
    assert body["context"]["payload"] == {"nav": "1.02"}
    assert body["context"]["task"]["position"] == "nav-anomaly-review"
    # 只把 max_tokens 交给服务端；timeout_s 是"这一步最多等多久"，落在客户端。
    assert body["budget"] == {"max_tokens": 4000}


def test_run_id_carries_position_prefix():
    transport = StubTransport([_card(), _finding()])
    client = _client([])
    client.transport = transport
    client.attach("nav-anomaly-review").check()
    sent = transport.calls[1][2]["run_id"]
    assert sent.startswith("nav-anomaly-review-nav.anomaly_review-")


def test_attach_honours_caller_run_id():
    """业务重跑同一笔时用业务单号当 run_id，服务端幂等就不会重复烧 token。"""
    transport = StubTransport([_card(), _finding(run_id="biz-001")])
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check(run_id="biz-001")
    assert transport.calls[1][2]["run_id"] == "biz-001"
    assert decision.run_id == "biz-001"


def test_escalate_degrades_to_review():
    card = _card()
    # 上游连续失败两次后仍失败：重试两次，第三次抛。
    transport = StubTransport(
        [card, sdk.UpstreamError("boom"), sdk.UpstreamError("boom"), sdk.UpstreamError("boom")]
    )
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check(payload={"nav": "1.02"})
    assert decision.verdict == "review"
    assert decision.degraded is True
    assert decision.degrade_to == "escalate"
    assert decision.finding.status == "error"


def test_read_position_can_degrade_to_pass():
    transport = StubTransport([_card(degrade="pass"), sdk.UpstreamError("boom")] * 1 + [sdk.UpstreamError("x")] * 2)
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check()
    assert decision.verdict == "pass"
    assert decision.degraded is True


def test_auth_error_is_never_degraded():
    """装了才跑不通的错不该降成 review，那只会把问题藏起来。"""
    transport = StubTransport([_card(), sdk.AuthError("key 不对", status=401)])
    client = _client([])
    client.transport = transport
    with pytest.raises(sdk.AuthError):
        client.attach("nav-anomaly-review").check()


def test_throttle_retries_once_then_gives_up():
    transport = StubTransport([_card(), sdk.ThrottledError("闸门", retry_after=0), sdk.ThrottledError("闸门", retry_after=0)])
    client = _client([])
    client.transport = transport
    decision = client.attach("nav-anomaly-review").check()
    assert decision.degraded is True
    # 一次原调用 + 一次重试
    assert len([c for c in transport.calls if c[1] == "/investigate"]) == 2


# ---------- ask / report / 补查 ----------


def test_ask_returns_finding():
    transport = StubTransport([_finding(conclusion="结论在这里")])
    client = _client([])
    client.transport = transport
    finding = client.ask("这笔调仓站得住吗", expert="redteam")
    assert finding.conclusion == "结论在这里"
    assert finding.evidence
    body = transport.calls[0][2]
    assert body["mode"] == "sync"
    assert body["question"] == "这笔调仓站得住吗"
    assert body["run_id"].startswith("ask-")


def test_ask_requires_question_or_position():
    client = _client([])
    with pytest.raises(sdk.ConfigError):
        client.ask("  ", expert="redteam")


def test_report_returns_run_id_and_stays_async():
    transport = StubTransport([{"run_id": "x", "status": "accepted"}])
    client = _client([])
    client.transport = transport
    run_id = client.report("nav.mismatch", {"nav": "1.02", "baseline": "1.00"}, expert="redteam", question="净值对不上")
    assert run_id.startswith("nav.mismatch-")
    body = transport.calls[0][2]
    assert body["mode"] == "async"
    assert body["context"]["event"]["type"] == "nav.mismatch"
    assert body["context"]["event"]["data"]["nav"] == "1.02"


def test_timeout_refetches_instead_of_rerunning():
    """超时后正确恢复是拿 run_id 去查，不是再跑一遍烧 token。"""
    transport = StubTransport([sdk.RequestTimeout("超时"), _finding(conclusion="补查拿到")])
    client = _client([])
    client.transport = transport
    finding = client.ask("问一句", expert="redteam")
    assert finding.conclusion == "补查拿到"
    assert [c[0] for c in transport.calls] == ["POST", "GET"]
    assert transport.calls[1][1].startswith("/investigate/")


def test_timeout_without_result_raises():
    transport = StubTransport([sdk.RequestTimeout("超时"), {"status": "pending", "run_id": "x"}])
    client = _client([])
    client.transport = transport
    with pytest.raises(sdk.RequestTimeout):
        client.ask("问一句", expert="redteam")


def test_self_check_reports_missing_position():
    transport = StubTransport([{"status": "ok", "positions": ["other"], "experts": ["redteam"], "db": "ok"}])
    client = _client([])
    client.transport = transport
    with pytest.raises(sdk.ConfigError):
        client.self_check(("nav-anomaly-review",))


def test_config_error_when_endpoint_missing():
    client = sdk.Client(requester="investment-system")
    with pytest.raises(sdk.TransportError):
        client.health()


def test_endpoint_accepts_full_investigate_url():
    from aiemployee_sdk.transport import Transport

    assert Transport("https://x.example/investigate").endpoint == "https://x.example"
    assert Transport("https://x.example/").url("/health") == "https://x.example/health"


# ---------- 端到端：真 HTTP ----------


@pytest.fixture
def live(data_dir):
    """起一个真 uvicorn，证明桩之外也能通。"""
    import uvicorn

    import api
    import ledger

    ledger.init_db()
    api._gate = None
    api._run_locks = {}

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = _time.time() + 15
    while not server.started and _time.time() < deadline:
        _time.sleep(0.05)
    if not server.started:
        pytest.fail("uvicorn 没起来")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        api._gate = None


def test_e2e_attach_through_real_http(live):
    client = sdk.Client(endpoint=live, requester="investment-system", api_key="test-investment-key")
    info = client.self_check(("nav-anomaly-review",))
    assert info["status"] == "ok"

    decision = client.attach("nav-anomaly-review", payload={"nav": "1.0213", "baseline": "1.0000"}).check()
    assert decision.verdict in ("pass", "review", "block")
    assert decision.finding.conclusion
    # 新版结论单不再复述问题原文，上下文里的具体数值出现在核查要点里。
    assert "1.0213" in " ".join(decision.finding.evidence)
    assert decision.degraded is False


def test_e2e_ask_and_report(live):
    client = sdk.Client(endpoint=live, requester="investment-system", api_key="test-investment-key")
    finding = client.ask("收盘复盘结论有没有被推翻", expert="redteam")
    assert finding.status == "ok"
    assert finding.run_id

    run_id = client.report("nav.mismatch", {"nav": "1.02"}, position="daily-close-review")
    assert run_id
    got = None
    for _ in range(60):
        got = client.get(run_id)
        if got is not None:
            break
        _time.sleep(0.1)
    assert got is not None and got.status == "ok"
