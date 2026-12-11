"""专家编辑接口：改卡、停用、新建、资产挂载。写盘落到临时副本。"""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway_experts", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)


@pytest.fixture
def client(tmp_path, monkeypatch, data_dir):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "06-experts", root / "06-experts")
    registry = root / "07-assets" / "registry" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    shutil.copy(ROOT / "07-assets" / "registry" / "registry.yaml", registry)

    monkeypatch.setattr(gateway.expert_edit, "EXPERTS_DIR", root / "06-experts")
    monkeypatch.setattr(gateway.expert_edit, "REGISTRY_PATH", registry)
    with TestClient(gateway.app) as c:
        c.repo = root
        yield c


def test_get_expert_returns_editable(client):
    body = client.get("/api/experts/reviewer").json()
    assert body["name"] == "评审专家"
    assert body["sections"]["职责"]
    assert body["persona"]["always_on"] is True


def test_get_unknown_expert_404(client):
    resp = client.get("/api/experts/nobody")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "EXPERT_NOT_FOUND"


def test_patch_expert_updates_card(client):
    resp = client.patch(
        "/api/experts/redteam",
        json={"name": "红队", "sections": {"边界": "只出判断，不改数据。"}},
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "红队"
    card = (client.repo / "06-experts/redteam/expert.md").read_text(encoding="utf-8")
    assert "name: 红队" in card
    assert "只出判断，不改数据。" in card


def test_patch_rejects_unknown_section(client):
    resp = client.patch("/api/experts/redteam", json={"sections": {"心情": "好"}})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "SECTION_UNKNOWN"


def test_status_toggle(client):
    assert client.post("/api/experts/reviewer/status", json={"status": "retired"}).json()[
        "status"
    ] == "retired"
    assert client.post("/api/experts/reviewer/status", json={"status": "active"}).json()[
        "status"
    ] == "active"


def test_create_expert_endpoint(client):
    resp = client.post(
        "/api/experts",
        json={"id": "qa-bot", "name": "质检", "expertise": ["抽检"], "sections": {"职责": "抽查。"}},
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == "qa-bot"
    registry = (client.repo / "07-assets/registry/registry.yaml").read_text(encoding="utf-8")
    assert "id: qa-bot" in registry


def test_bind_and_unbind_asset(client):
    resp = client.post("/api/experts/reviewer/assets", json={"asset_id": "read-context@1.0.0", "on": True})
    assert resp.status_code == 200
    assert "reviewer" in resp.json()["used_by"]
    resp = client.post("/api/experts/reviewer/assets", json={"asset_id": "read-context@1.0.0", "on": False})
    assert "reviewer" not in resp.json()["used_by"]


def test_bind_unknown_asset_400(client):
    resp = client.post("/api/experts/reviewer/assets", json={"asset_id": "nope@1.0.0"})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "ASSET_NOT_FOUND"


def test_set_used_by_from_asset_pool(client):
    resp = client.post(
        "/api/assets/investigate@1.0.0/used_by", json={"used_by": ["redteam", "senior-dev"]}
    )
    assert resp.status_code == 200
    assert resp.json()["used_by"] == ["redteam", "senior-dev"]


def test_set_used_by_rejects_bad_payload(client):
    resp = client.post("/api/assets/investigate@1.0.0/used_by", json={"used_by": "redteam"})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "USED_BY_INVALID"
