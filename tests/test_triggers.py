"""触发规则：cron 匹配、三段式条件、三种动作、总开关。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
import yaml

import triggers


def _rules(tmp_path, monkeypatch, spec: dict) -> None:
    path = tmp_path / "triggers.yaml"
    path.write_text(yaml.safe_dump({"triggers": spec}, allow_unicode=True), encoding="utf-8")
    monkeypatch.setattr(triggers, "TRIGGERS_PATH", path)


def test_cron_matches_weekday_close():
    moment = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)  # 周四
    assert triggers.cron_matches("30 15 * * 1-5", moment)
    assert not triggers.cron_matches("30 15 * * 0,6", moment)
    assert not triggers.cron_matches("0 15 * * 1-5", moment)
    assert triggers.cron_matches("*/15 * * * *", moment)
    assert triggers.cron_matches("30 15 * * *", moment)


def test_cron_rejects_bad_expression():
    moment = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)
    assert not triggers.cron_matches("30 15 * *", moment)
    assert not triggers.cron_matches("", moment)


def test_conditions_hold_operators():
    ctx = {"finding": {"confidence": 0.4}, "scope": "day", "ratio": 0.6, "tags": ["a", "b"]}
    assert triggers.conditions_hold([{"field": "finding.confidence", "op": "lt", "value": 0.6}], ctx)
    assert not triggers.conditions_hold([{"field": "finding.confidence", "op": "gte", "value": 0.6}], ctx)
    assert triggers.conditions_hold([{"field": "scope", "op": "eq", "value": "day"}], ctx)
    assert triggers.conditions_hold([{"field": "scope", "op": "in", "value": ["day", "hour"]}], ctx)
    assert triggers.conditions_hold([{"field": "tags", "op": "contains", "value": "a"}], ctx)
    assert not triggers.conditions_hold([{"field": "missing", "op": "eq", "value": 1}], ctx)
    assert triggers.conditions_hold([], ctx), "无条件等于恒成立"


def test_run_due_skipped_when_global_switch_off(tmp_path, monkeypatch, data_dir):
    _rules(tmp_path, monkeypatch, {"enabled": False, "rules": []})
    result = asyncio.run(triggers.run_due())
    assert result["status"] == "skipped"
    assert result["reason"] == "TRIGGERS_DISABLED"


def test_run_due_notifies_matching_rule(tmp_path, monkeypatch, data_dir):
    _rules(
        tmp_path,
        monkeypatch,
        {
            "enabled": True,
            "rules": [
                {
                    "id": "close-review",
                    "enabled": True,
                    "kind": "schedule",
                    "cron": "30 15 * * 1-5",
                    "action": "notify",
                },
                {
                    "id": "weekend-only",
                    "enabled": True,
                    "kind": "schedule",
                    "cron": "30 15 * * 0,6",
                    "action": "notify",
                },
                {
                    "id": "switched-off",
                    "enabled": False,
                    "kind": "schedule",
                    "cron": "30 15 * * 1-5",
                    "action": "notify",
                },
            ],
        },
    )
    moment = datetime(2026, 12, 10, 15, 30, tzinfo=timezone.utc)
    result = asyncio.run(triggers.run_due(now=moment))
    assert result["status"] == "ok"
    assert [item["id"] for item in result["ran"]] == ["close-review"]
    assert result["ran"][0]["status"] == "notified"

    again = asyncio.run(triggers.run_due(now=moment))
    assert again["ran"] == [], "同一分钟不重复跑"


def test_run_due_dispatch_calls_back_once(tmp_path, monkeypatch, data_dir):
    _rules(
        tmp_path,
        monkeypatch,
        {
            "enabled": True,
            "rules": [
                {
                    "id": "auto-review",
                    "enabled": True,
                    "kind": "schedule",
                    "cron": "0 9 * * *",
                    "action": "dispatch",
                    "expert": "redteam",
                    "question": "早盘复盘",
                }
            ],
        },
    )
    sent: list[dict] = []

    async def fake_dispatch(payload):
        sent.append(payload)
        return 200, {"status": "ok"}

    moment = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    result = asyncio.run(triggers.run_due(now=moment, dispatch=fake_dispatch))
    assert result["ran"][0]["status"] == "dispatched"
    assert len(sent) == 1
    assert sent[0]["expert"] == "redteam"
    assert sent[0]["run_id"].startswith("trg-auto-review-")


def test_run_due_dispatch_failure_is_recorded(tmp_path, monkeypatch, data_dir):
    _rules(
        tmp_path,
        monkeypatch,
        {
            "enabled": True,
            "rules": [
                {
                    "id": "fail-rule",
                    "enabled": True,
                    "kind": "schedule",
                    "cron": "0 9 * * *",
                    "action": "dispatch",
                    "expert": "redteam",
                    "question": "早盘复盘",
                }
            ],
        },
    )

    async def boom(payload):
        raise RuntimeError("expert-service 不在")

    moment = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    result = asyncio.run(triggers.run_due(now=moment, dispatch=boom))
    assert result["ran"][0]["status"] == "failed"
    assert result["ran"][0]["code"] == "DISPATCH_ERROR"
    lasts = triggers.last_runs()
    assert lasts["fail-rule"]["status"] == "failed"


def test_run_event_matches_conditions(tmp_path, monkeypatch, data_dir):
    _rules(
        tmp_path,
        monkeypatch,
        {
            "enabled": True,
            "rules": [
                {
                    "id": "low-confidence",
                    "enabled": True,
                    "kind": "event",
                    "event": "flow_step_done",
                    "action": "confirm",
                    "conditions": [{"field": "finding.confidence", "op": "lt", "value": 0.6}],
                }
            ],
        },
    )
    hit = asyncio.run(triggers.run_event("flow_step_done", {"finding": {"confidence": 0.3}}))
    assert hit[0]["id"] == "low-confidence"
    assert hit[0]["status"] == "pending_confirm"
    missed = asyncio.run(triggers.run_event("flow_step_done", {"finding": {"confidence": 0.9}}))
    assert missed == []


def test_list_triggers_reports_repo_file():
    data = triggers.list_triggers()
    assert "enabled" in data
    assert isinstance(data["rules"], list)
    for rule in data["rules"]:
        assert "id" in rule
        assert rule.get("kind") in ("schedule", "event")
