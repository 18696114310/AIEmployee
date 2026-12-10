"""P4：审计先落盘、授权闸门、旁路直写拦截。"""
from __future__ import annotations

import json

import lint
import write_channel


def test_audit_pending_before_committed(data_dir):
    target = data_dir / "out" / "note.txt"
    receipt = write_channel.write_guarded(
        {"target": str(target), "payload": "hello", "risk": "low", "requester": "test"}
    )
    assert receipt["status"] == "committed"
    assert target.read_text(encoding="utf-8") == "hello"
    lines = [json.loads(x) for x in (data_dir / "audit.log").read_text(encoding="utf-8").splitlines()]
    statuses = [x["status"] for x in lines]
    assert statuses.index("pending") < statuses.index("committed")


def test_high_risk_requires_authorization(data_dir):
    target = data_dir / "out" / "guarded.txt"
    receipt = write_channel.write_guarded(
        {"target": str(target), "payload": "x", "risk": "high", "requester": "test"}
    )
    assert receipt["status"] == "AUTHORIZATION_REQUIRED"
    assert not target.exists()

    write_channel.authorize("A-001", str(target))
    receipt = write_channel.write_guarded(
        {
            "target": str(target),
            "payload": "x",
            "risk": "high",
            "requester": "test",
            "authorization": "A-001",
        }
    )
    assert receipt["status"] == "committed"


def test_lint_reports_no_bypass_write():
    assert lint.scan() == []
