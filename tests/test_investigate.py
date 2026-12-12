"""P0/P1：/investigate 主链、幂等、鉴权、异步与并发隔离。"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import api
import ledger
from config import load_provision
from schemas import InvestigateRequest

HEADERS = {"X-API-Key": "test-investment-key"}
BASE = {
    "run_id": "run-1",
    "requester": "investment-system",
    "expert": "redteam",
    "question": "这笔调仓的收益率结论站得住吗？",
    "context": {"nav": "1.05", "drawdown": "0.03"},
    "mode": "sync",
}


def _client(data_dir):
    ledger.init_db()
    return TestClient(api.app)


def test_sync_investigate_returns_finding(data_dir):
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=BASE, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    assert body["expert"] == "redteam"
    assert body["conclusion"]
    assert body["evidence"]
    assert 0 <= body["confidence"] <= 1
    assert body["proposed_change"]["executed"] is False
    assert body["usage"]["input_tokens"] > 0


def test_idempotent_run_id(data_dir):
    with _client(data_dir) as client:
        first = client.post("/investigate", json=BASE, headers=HEADERS).json()
        second = client.post("/investigate", json=BASE, headers=HEADERS).json()
    assert first == second
    assert ledger.get("run-1")["status"] == "ok"


def test_run_id_conflict(data_dir):
    with _client(data_dir) as client:
        client.post("/investigate", json=BASE, headers=HEADERS)
        changed = {**BASE, "question": "换一个问题"}
        resp = client.post("/investigate", json=changed, headers=HEADERS)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "RUN_ID_CONFLICT"


def test_unauthorized(data_dir):
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=BASE, headers={"X-API-Key": "wrong"})
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "REQUESTER_UNAUTHORIZED"


def test_async_polling(data_dir):
    body = {**BASE, "run_id": "run-async", "mode": "async"}
    with _client(data_dir) as client:
        resp = client.post("/investigate", json=body, headers=HEADERS)
        assert resp.status_code == 202
        assert resp.json()["status"] == "accepted"
        got = None
        for _ in range(50):
            # 读结论要带钥匙：没有身份就没有这笔账。
            poll = client.get("/investigate/run-async", headers=HEADERS)
            if poll.status_code == 200:
                got = poll.json()
                break
        assert got is not None, "异步结果未落盘"
        assert got["run_id"] == "run-async"
        assert got["status"] == "ok"


def test_concurrent_runs_do_not_share_context(data_dir):
    """同一进程内并发多个 run_id，各自 context 不串。"""
    ledger.init_db()
    entry = load_provision()["requesters"][0]
    api._gate = None
    api._run_locks = {}

    async def one(index: int):
        req = InvestigateRequest(
            run_id=f"run-{index}",
            requester="investment-system",
            expert="redteam",
            question="检查结果",
            context={f"key-{index}": f"value-{index}"},
        )
        return await api._execute(req, entry)

    async def gather():
        return await asyncio.gather(*(one(i) for i in range(12)))

    results = asyncio.run(gather())
    import re

    for i, result in enumerate(results):
        keys = set(re.findall(r"context\.key-\d+", " ".join(result["evidence"])))
        assert keys == {f"context.key-{i}"}, (i, result["evidence"])
