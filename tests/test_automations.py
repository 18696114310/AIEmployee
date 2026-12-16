"""SOP 自动化：定时新建流程、配置保存在数据卷、不写定义文件。"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway_auto", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)

TZ8 = timezone(timedelta(hours=8))
BASE = {
    "project": "investment-system",
    "name": "每日净值审计",
    "sop_id": "nav-audit@1.0.0",
    "cron": "0 8 * * 1-5",
    "context": {"nav": 1.05, "baseline": 1.02},
    "enabled": True,
    "operator": "Owner",
}


@pytest.fixture
def client(data_dir, monkeypatch):
    monkeypatch.setenv("AUTOMATION_ENABLED", "off")
    with TestClient(gateway.app) as c:
        yield c


def test_create_list_update_toggle_delete(client):
    created = client.post("/api/automations", json=BASE)
    assert created.status_code == 200, created.text
    item = created.json()
    auto_id = item["id"]
    assert auto_id.startswith("auto-nav-audit-")
    assert item["name"] == "每日净值审计"
    assert item["sop_id"] == "nav-audit@1.0.0"
    assert item["context"] == {"nav": 1.05, "baseline": 1.02}
    assert item["enabled"] is True
    assert item["last_run"] is None

    listing = client.get("/api/projects/investment-system/automations").json()
    assert any(x["id"] == auto_id for x in listing)
    assert client.get("/api/projects/comics-studio/automations").json() == []

    patched = client.patch(f"/api/automations/{auto_id}", json={
        "name": "工作日净值审计",
        "cron": "30 8 * * 1-5",
        "context": {"nav": 1.1},
    })
    assert patched.status_code == 200
    item = patched.json()
    assert item["name"] == "工作日净值审计"
    assert item["cron"] == "30 8 * * 1-5"
    assert item["context"] == {"nav": 1.1}

    off = client.post(f"/api/automations/{auto_id}/toggle", json={"enabled": False})
    assert off.status_code == 200
    assert off.json()["enabled"] is False

    deleted = client.delete(f"/api/automations/{auto_id}")
    assert deleted.status_code == 200
    assert client.get("/api/projects/investment-system/automations").json() == []
    assert client.delete(f"/api/automations/{auto_id}").status_code == 404


def test_validation_errors(client):
    bad = client.post("/api/automations", json={**BASE, "cron": "0 8 * *"})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "CRON_INVALID"
    bad_range = client.post("/api/automations", json={**BASE, "cron": "99 8 * * *"})
    assert bad_range.status_code == 400
    assert bad_range.json()["detail"]["code"] == "CRON_INVALID"
    bad_ctx = client.post("/api/automations", json={**BASE, "context": ["bad"]})
    assert bad_ctx.status_code == 400
    assert bad_ctx.json()["detail"]["code"] == "CONTEXT_INVALID"
    bad_sop = client.post("/api/automations", json={**BASE, "sop_id": "no-such-sop@1.0.0"})
    assert bad_sop.status_code == 400
    assert bad_sop.json()["detail"]["code"] == "SOP_NOT_FOUND"
    no_name = client.post("/api/automations", json={**BASE, "name": " "})
    assert no_name.status_code == 400
    assert no_name.json()["detail"]["code"] == "NAME_REQUIRED"


def test_context_template_from_data_volume(client, data_dir):
    template = {
        "templates": [
            {
                "project": "comics-studio",
                "sop_id": "comics-monitor@1.0.0",
                "name": "古人如何过冬（真实公开资料）",
                "context": {"task_title": "古人如何过冬", "candidates": [{"topic_id": "real-001"}]},
            }
        ]
    }
    (data_dir / "context_templates.json").write_text(
        json.dumps(template, ensure_ascii=False), encoding="utf-8"
    )
    r = client.get(
        "/api/automations/context-template",
        params={"project": "comics-studio", "sop_id": "comics-monitor@1.0.0"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "古人如何过冬（真实公开资料）"
    assert body["context"] == {"task_title": "古人如何过冬", "candidates": [{"topic_id": "real-001"}]}

    missing = client.get(
        "/api/automations/context-template",
        params={"project": "comics-studio", "sop_id": "nav-audit@1.0.0"},
    )
    assert missing.status_code == 200
    assert missing.json()["context"] == {}


def test_run_now_creates_normal_flow_with_runtime_context(client, data_dir):
    created = client.post("/api/automations", json=BASE).json()
    auto_id = created["id"]
    result = client.post(f"/api/automations/{auto_id}/run", json={"operator": "Owner"})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "created"
    assert body["title"] == "每日净值审计"

    flow = client.get(f"/api/flows/{body['run_id']}").json()
    assert flow["title"] == "每日净值审计"
    assert flow["project"] == "investment-system"
    assert flow["sop_id"] == "nav-audit@1.0.0"
    assert flow["context"] == BASE["context"]
    assert flow["status"] == "in_progress"
    assert flow["steps"][0]["status"] == "ready"
    assert (data_dir / "taskdb.sqlite3").exists()

    listed = client.get("/api/projects/investment-system/automations").json()
    last = next(x for x in listed if x["id"] == auto_id)["last_run"]
    assert last["status"] == "created"
    assert last["run_id"] == body["run_id"]


def test_run_due_fires_once_per_minute_and_skips_disabled(client):
    created = client.post("/api/automations", json=BASE).json()
    auto_id = created["id"]
    # 2026-12-17 是周四，0 8 * * 1-5 命中北京时间 08:00
    moment = datetime(2026, 12, 17, 8, 0, 30, tzinfo=TZ8)
    first = gateway.automation.run_due(now=moment)
    assert first["status"] == "ok"
    assert len(first["created"]) == 1
    item = first["created"][0]
    assert item["automation_id"] == auto_id
    assert item["status"] == "created"
    assert item["run_id"].startswith(auto_id)
    flow = client.get(f"/api/flows/{item['run_id']}").json()
    assert flow["title"] == "每日净值审计"
    assert flow["context"] == BASE["context"]

    # 同一分钟再次扫描不重复建流程
    again = gateway.automation.run_due(now=moment + timedelta(seconds=15))
    assert again["created"] == []

    # 停用后下一个周一也不触发
    client.post(f"/api/automations/{auto_id}/toggle", json={"enabled": False})
    monday = datetime(2026, 12, 21, 8, 0, 10, tzinfo=TZ8)
    off = gateway.automation.run_due(now=monday)
    assert off["created"] == []
