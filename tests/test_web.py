"""Web 网关：项目视角只读接口、两级职责、KPI 与密钥隔离。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)


@pytest.fixture
def client(data_dir):
    with TestClient(gateway.app) as c:
        yield c


def test_index_served(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "one-company" in resp.text
    assert "project-list" in resp.text


def test_projects_list(client):
    data = client.get("/api/projects").json()
    assert any(p["id"] == "investment-system" for p in data)
    p = next(p for p in data if p["id"] == "investment-system")
    assert p["staff"] >= 2
    assert "busy" in p and p["busy"] >= 0


def test_project_detail_summary(client):
    data = client.get("/api/projects/investment-system").json()
    assert data["id"] == "investment-system"
    assert set(data["summary"]) >= {"departments", "staff", "busy", "today_calls"}
    assert data["summary"]["departments"] >= 2


def test_project_staff_duty_and_kpi(client):
    data = client.get("/api/projects/investment-system/staff").json()
    dept = next(d for d in data if d["dept"] == "gm")
    minister = dept["minister"]
    assert minister["role"] == "minister"
    assert minister["duty"]["label"] == "部长 · 管人"
    assert "排班" in minister["duty"]["scope"]
    assert "不接具体任务" in minister["duty"]["limit"]
    redteam = next(b for b in dept["experts"] if b["id"] == "redteam")
    assert redteam["role"] == "expert"
    assert redteam["duty"]["label"] == "专家 · 做事"
    assert "dutyText" in redteam
    assert set(redteam["kpi"]) >= {"delivered", "calls", "confidence", "tokens", "adoption", "hit_rate"}


def test_project_staff_busy_from_task_queue(client, data_dir):
    task_queue = gateway.task_queue
    task_queue.init_db()
    task_queue.create_task(
        "web-busy-1", "investment-system", "评审结论", severity="major", worker="redteam"
    )
    receipt = task_queue.claim("redteam")
    assert receipt["task_id"] == "web-busy-1"
    staff = client.get("/api/projects/investment-system/staff").json()
    dept = next(d for d in staff if d["dept"] == "gm")
    redteam = next(b for b in dept["experts"] if b["id"] == "redteam")
    assert redteam["status"] == "busy"
    assert redteam["current"]["id"] == "web-busy-1"
    detail = client.get("/api/projects/investment-system").json()
    assert detail["summary"]["busy"] >= 1


def test_project_investigations_from_execution(client, data_dir):
    from config import data_dir as expert_data_dir
    import ledger

    ledger.init_db()
    ledger.put_pending("web-ex-1", "hash", "redteam", "2026-12-10T00:00:00+00:00")
    ledger.put_result(
        "web-ex-1",
        {"conclusion": "证据不足", "confidence": 0.66, "evidence": [], "proposed_change": {}},
        {"input_tokens": 10, "output_tokens": 5},
        "2026-12-10T00:01:00+00:00",
    )
    rows = client.get("/api/projects/investment-system/investigations").json()
    hit = next((r for r in rows if r["run_id"] == "web-ex-1"), None)
    assert hit is not None
    assert hit["conclusion"] == "证据不足"
    assert hit["expert"] == "redteam"

    staff = client.get("/api/projects/investment-system/staff").json()
    dept = next(d for d in staff if d["dept"] == "gm")
    redteam = next(b for b in dept["experts"] if b["id"] == "redteam")
    assert redteam["kpi"]["calls"] >= 1
    assert redteam["kpi"]["confidence"] is not None
    assert redteam["kpi"]["tokens"] >= 15


def test_project_tasks_and_review_flow(client, data_dir):
    task_queue = gateway.task_queue
    task_queue.init_db()
    task_queue.create_task("web-1", "investment-system", "评审结论", severity="major")
    listed = client.get("/api/projects/investment-system/tasks").json()
    assert any(t["id"] == "web-1" for t in listed)
    assert client.post("/api/tasks/claim", json={"worker": "reviewer"}).json()["task_id"] == "web-1"
    assert client.post("/api/tasks/web-1/complete", json={"artifact": "doc/result.md"}).json()["status"] == "ok"
    assert client.post("/api/tasks/web-1/review", json={"decision": "revise", "comment": "证据不足"}).json()["status"] == "ok"
    assert task_queue.get_task("web-1")["status"] == "pending"


def test_project_audit_filtered(client, data_dir):
    from write_channel import write_guarded

    write_guarded(
        {"target": str(data_dir / "investment-system" / "x.txt"), "payload": "x", "risk": "low", "requester": "test"}
    )
    write_guarded(
        {"target": str(data_dir / "other-project" / "y.txt"), "payload": "y", "risk": "low", "requester": "test"}
    )
    records = client.get("/api/projects/investment-system/audit").json()
    assert any(r["status"] == "committed" for r in records)
    assert all("other-project" not in str(r.get("target", "")) for r in records)


def test_investigate_injects_requester_and_key(client, monkeypatch):
    """浏览器不传 requester，密钥由网关注入，前端看不到。"""
    captured = {}

    class FakeResponse:
        status_code = 200

        @staticmethod
        def json():
            return {
                "run_id": "proxy-1", "expert": "redteam", "conclusion": "ok",
                "evidence": [], "confidence": 0.7, "proposed_change": {},
                "usage": {"input_tokens": 1, "output_tokens": 1}, "status": "ok",
            }

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return FakeResponse()

    monkeypatch.setenv("INVESTMENT_SYSTEM_API_KEY", "server-only-key")
    monkeypatch.setattr(gateway.httpx, "AsyncClient", FakeClient)
    resp = client.post(
        "/api/investigate",
        json={
            "run_id": "proxy-1", "expert": "redteam", "question": "看看这个结论",
            "context": {"nav": "1.05"}, "mode": "sync", "requester": "attacker-project",
        },
    )
    assert resp.status_code == 200
    assert captured["json"]["requester"] == "investment-system"
    assert captured["headers"]["X-API-Key"] == "server-only-key"
    assert captured["url"].endswith("/investigate")
    assert "attacker-project" not in str(captured)


def test_catalog_lists_experts_channels_departments(client):
    data = client.get("/api/catalog").json()
    assert any(e["id"] == "redteam" for e in data["experts"])
    assert "web" in data["channels"]
    assert set(data["departments"]) == {"gm", "general", "market", "product", "rd"}


def _expert_repo(tmp_path, monkeypatch, owners):
    """最小仓库：只放 bootstrap 校验要读的专家卡、注册表与通道清单。

    owners: {专家 id: 归属项目列表}。空列表表示还没归属任何项目。
    用它才能测「新项目能接谁」——真仓里所有人都已经有主了。
    """
    root = tmp_path / "repo"
    lines = ["version: 1", "assets:"]
    for expert_id, used_by in owners.items():
        folder = root / "06-experts" / expert_id
        folder.mkdir(parents=True)
        (folder / "expert.md").write_text(
            "---\nid: {i}\nkind: expert\nname: {i}\nversion: 1.0.0\nused_by: [{u}]\n---\n# {i}\n".format(
                i=expert_id, u=", ".join(used_by)
            ),
            encoding="utf-8",
        )
        lines.append(f"  - id: {expert_id}\n    kind: expert\n    path: 06-experts/{expert_id}")
    registry = root / "07-assets" / "registry" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    registry.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "interfaces.yaml").write_text("interfaces:\n  - id: web\n", encoding="utf-8")
    monkeypatch.setattr(gateway.bootstrap, "REPO_ROOT", root)
    monkeypatch.setattr(gateway.bootstrap, "ASSETS_DIR", root / "07-assets")
    return root


def test_project_draft_does_not_write(client, tmp_path, monkeypatch):
    root = _expert_repo(tmp_path, monkeypatch, {"alice": []})
    spec = {
        "project": "new-project",
        "name": "新项目",
        "departments": [{"id": "gm", "minister": "alice", "experts": []}],
        "channels": ["web"],
    }
    result = client.post("/api/projects/draft", json=spec).json()
    assert result["status"] == "DRAFT"
    assert any(Path(d["target"]).parent.name == "new-project" and Path(d["target"]).name == "service.yaml" for d in result["plan"]["drafts"])
    assert not (root / "10-projects" / "new-project").exists()


def test_project_draft_rejects_seat_conflict(client, tmp_path, monkeypatch):
    _expert_repo(tmp_path, monkeypatch, {"alice": []})
    spec = {
        "project": "bad-project",
        "name": "冲突项目",
        "departments": [{"id": "gm", "minister": "alice", "experts": ["alice"]}],
        "channels": ["web"],
    }
    result = client.post("/api/projects/draft", json=spec).json()
    assert result["status"] == "FAIL"
    assert result["code"] == "SEAT_CONFLICT"


def test_project_draft_rejects_borrowed_expert(client, tmp_path, monkeypatch):
    """新项目接走别的项目专属的人：他不在本项目发牌名单里，接进来也调不动。"""
    _expert_repo(tmp_path, monkeypatch, {"outsider": ["investment-system"]})
    spec = {
        "project": "new-project",
        "name": "新项目",
        "departments": [{"id": "gm", "minister": "outsider", "experts": []}],
        "channels": ["web"],
    }
    result = client.post("/api/projects/draft", json=spec).json()
    assert result["status"] == "FAIL"
    assert result["code"] == "EXPERT_BORROWED"


def test_project_apply_requires_authorization(client, tmp_path, monkeypatch):
    monkeypatch.setattr(gateway.bootstrap, "REPO_ROOT", tmp_path)
    spec = {
        "project": "new-project",
        "name": "新项目",
        "departments": [{"id": "gm", "minister": "reviewer", "experts": ["redteam"]}],
        "channels": ["web"],
    }
    resp = client.post("/api/projects/apply", json={"spec": spec})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "AUTHORIZATION_REQUIRED"
    assert not (tmp_path / "10-projects" / "new-project").exists()


def test_project_apply_with_authorization_writes(client, tmp_path, monkeypatch):
    import bootstrap as bootstrap_module
    import service as service_module

    for folder in ("06-experts/reviewer", "06-experts/redteam", "07-assets/registry"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    for expert in ("reviewer", "redteam"):
        (tmp_path / "06-experts" / expert / "expert.md").write_text("---", encoding="utf-8")
    (tmp_path / "07-assets" / "registry" / "registry.yaml").write_text(
        (ROOT / "07-assets" / "registry" / "registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "interfaces.yaml").write_text(
        (ROOT / "interfaces.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(gateway.bootstrap, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(gateway.bootstrap, "ASSETS_DIR", tmp_path / "07-assets")
    monkeypatch.setattr(bootstrap_module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(bootstrap_module, "ASSETS_DIR", tmp_path / "07-assets")
    monkeypatch.setattr(bootstrap_module, "DEPARTMENTS", ["gm", "general", "market", "product", "rd"])
    monkeypatch.setattr(service_module, "REPO_ROOT", tmp_path)
    spec = {
        "project": "new-project",
        "name": "新项目",
        "departments": [{"id": "gm", "minister": "reviewer", "experts": ["redteam"]}],
        "channels": ["web"],
    }
    done = client.post(
        "/api/projects/apply", json={"spec": spec, "authorization": "A-NEW-PROJECT"}
    ).json()
    assert done["status"] == "applied"
    assert (tmp_path / "10-projects" / "new-project" / "service.yaml").exists()
    assert (tmp_path / "08-staffing" / "new-project" / "gm.yaml").exists()


def test_asset_validate_and_simulate_are_readonly(client):
    result = client.post(
        "/api/assets/validate", json={"kind": "skill", "name": "web-check", "scope": ["investment-system"]}
    ).json()
    assert result["status"] == "PASS"
    assert result["id"] == "web-check@1.0.0"
    assert not (ROOT / "07-assets" / "skills" / "web-check@1.0.0").exists()
    impact = client.post("/api/assets/simulate", json={"id": "variance-triage@1.0.0"}).json()
    assert impact["status"] == "PASS"
    assert "redteam" in impact["affected_experts"]


def test_asset_deploy_requires_authorization(client, tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    (assets / "templates").mkdir(parents=True)
    (assets / "registry").mkdir()
    (assets / "tools").mkdir()
    (assets / "templates" / "skill.md").write_text(
        (ROOT / "04-templates" / "skill.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (assets / "registry" / "registry.yaml").write_text(
        (ROOT / "07-assets" / "registry" / "registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(gateway.asset_add, "ASSETS_DIR", assets)
    monkeypatch.setattr(gateway.asset_add, "REGISTRY_PATH", assets / "registry" / "registry.yaml")
    monkeypatch.setattr(gateway.asset_add, "TEMPLATES_DIR", assets / "templates")
    monkeypatch.setattr(gateway.asset_add, "REPO_ROOT", tmp_path)
    validated = client.post("/api/assets/validate", json={"kind": "skill", "name": "web-only"}).json()
    plan = validated["plan"]
    plan["target"] = str(tmp_path / "assets" / "skills" / "web-only@1.0.0" / "SKILL.md")
    plan["registry_entry"]["path"] = "assets/skills/web-only@1.0.0"

    denied = client.post("/api/assets/deploy", json={"plan": plan})
    assert denied.status_code == 400
    assert denied.json()["detail"]["code"] == "AUTHORIZATION_REQUIRED"
    assert not (tmp_path / "assets" / "skills" / "web-only@1.0.0").exists()

    done = client.post(
        "/api/assets/deploy", json={"plan": plan, "authorization": "A-WEB-ASSET"}
    ).json()
    assert done["status"] == "deployed"
    assert (tmp_path / "assets" / "skills" / "web-only@1.0.0" / "SKILL.md").exists()


def test_assets_list_readonly(client):
    data = client.get("/api/assets").json()
    assert any(a["kind"] == "sop" for a in data)
    assert any(a["id"] == "redteam" for a in data)

def test_asset_validate_auto_generates_pinyin_id(client):
    result = client.post("/api/assets/validate", json={"kind": "expert", "name": "钱学森"}).json()
    assert result["status"] == "PASS"
    assert result["id"] == "qian-xue-sen"

    bad = client.post("/api/assets/validate", json={"kind": "expert", "name": "龘靐"}).json()
    assert bad["status"] == "FAIL"
    assert bad["code"] == "VALIDATION_FAILED"


def test_expert_deploy_writes_card_persona_and_registry(client, tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    (assets / "templates").mkdir(parents=True)
    (assets / "registry").mkdir()
    (assets / "templates" / "expert.md").write_text(
        (ROOT / "04-templates" / "expert.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    registry = assets / "registry" / "registry.yaml"
    registry.write_text(
        (ROOT / "07-assets/registry/registry.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(gateway.asset_add, "ASSETS_DIR", assets)
    monkeypatch.setattr(gateway.asset_add, "REGISTRY_PATH", registry)
    monkeypatch.setattr(gateway.asset_add, "TEMPLATES_DIR", assets / "templates")
    monkeypatch.setattr(gateway.asset_add, "REPO_ROOT", tmp_path)

    validated = client.post(
        "/api/assets/validate",
        json={"kind": "expert", "name": "严法布", "asset_id": "legal-officer"},
    ).json()
    plan = validated["plan"]
    done = client.post(
        "/api/assets/deploy", json={"plan": plan, "authorization": "A-LEGAL-OFFICER"}
    ).json()
    assert done["status"] == "deployed", done
    assert (tmp_path / "06-experts" / "legal-officer" / "expert.md").exists()
    assert (tmp_path / "06-experts" / "legal-officer" / "persona.md").exists()
    assert "legal-officer" in registry.read_text(encoding="utf-8")

def test_suggest_id_endpoint(client):
    result = client.post("/api/assets/suggest-id", json={"name": "严法布"}).json()
    assert result["id"] == "yan-fa-bu"
    assert result["status"] == "PASS"


def test_set_minister_replaces_and_drops_expert_seat(client, tmp_path, monkeypatch):
    """/minister 换人：新人选若是本部门专家，一并卸掉专家席，避免 SEAT_CONFLICT。"""
    staff_root = tmp_path / "08-staffing" / "temp-proj"
    staff_root.mkdir(parents=True)
    (staff_root / "rd.yaml").write_text(
        "project: temp-proj\ndept: rd\nminister: reviewer\nexperts: [yan-fa-bu]\nstatus: active\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")

    done = client.post(
        "/api/projects/temp-proj/depts/rd/minister", json={"expert_id": "yan-fa-bu"}
    ).json()
    assert done["status"] if "status" in done else True
    assert done["minister"] == "yan-fa-bu"
    assert done["previous"] == "reviewer"
    assert done["removed_from_experts"] is True
    card = (staff_root / "rd.yaml").read_text(encoding="utf-8")
    assert "minister: yan-fa-bu" in card
    assert "experts: []" in card


def test_set_minister_same_person_is_noop(client, tmp_path, monkeypatch):
    staff_root = tmp_path / "08-staffing" / "temp-proj"
    staff_root.mkdir(parents=True)
    card = staff_root / "rd.yaml"
    card.write_text(
        "project: temp-proj\ndept: rd\nminister: yan-fa-bu\nexperts: []\nstatus: active\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")
    before = card.read_text(encoding="utf-8")
    done = client.post(
        "/api/projects/temp-proj/depts/rd/minister", json={"expert_id": "yan-fa-bu"}
    ).json()
    assert done["changed"] is False
    assert card.read_text(encoding="utf-8") == before


def test_set_minister_rejects_unregistered_expert(client, tmp_path, monkeypatch):
    staff_root = tmp_path / "08-staffing" / "temp-proj"
    staff_root.mkdir(parents=True)
    (staff_root / "rd.yaml").write_text(
        "project: temp-proj\ndept: rd\nminister: reviewer\nexperts: []\nstatus: active\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")
    monkeypatch.setattr(
        gateway.staffing_edit, "EXPERTS_DIR", tmp_path / "06-experts"
    )
    (tmp_path / "06-experts" / "ghost").mkdir(parents=True)
    (tmp_path / "06-experts" / "ghost" / "expert.md").write_text("---\nname: 幽灵\n---\n", encoding="utf-8")
    resp = client.post(
        "/api/projects/temp-proj/depts/rd/minister", json={"expert_id": "ghost"}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "EXPERT_NOT_REGISTERED"


def test_update_status_endpoint(client, monkeypatch, tmp_path):
    """前端轮询的进度接口：状态文件里是什么就回什么。"""
    folder = tmp_path / "update"
    folder.mkdir()
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(folder))
    (folder / "status.json").write_text(json.dumps({"phase": "done", "message": "已更新"}), encoding="utf-8")
    data = client.get("/api/system/update/status").json()
    assert data["phase"] == "done"
    assert data["message"] == "已更新"


def test_update_endpoint_hands_off_to_updater(client, monkeypatch, tmp_path):
    """有 updater 时只写请求文件就返回，不在这儿等 pull 跑完。"""
    folder = tmp_path / "update"
    folder.mkdir()
    (folder / "updater.alive").write_text("2026-12-14T12:00:00+00:00", encoding="utf-8")
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_DIR", str(folder))
    monkeypatch.setenv("AIEMPLOYEE_UPDATE_MODE", "sidecar")
    monkeypatch.setenv("APP_MODE", "image")

    resp = client.post("/api/system/update", json={"confirm": "UPDATE"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "dispatched"
    assert (folder / "request.json").exists()
    assert client.get("/api/system/update/status").json()["phase"] == "queued"


def test_update_endpoint_needs_confirmation(client):
    resp = client.post("/api/system/update", json={"confirm": "update"})
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "CONFIRM_REQUIRED"


def test_set_minister_rejects_expert_from_another_project(client, tmp_path, monkeypatch):
    """别项目专属的人坐进本项目部长位：不在本项目发牌名单里，调用一律 403。"""
    (tmp_path / "08-staffing" / "temp-proj").mkdir(parents=True)
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")
    resp = client.post(
        "/api/projects/temp-proj/depts/rd/minister", json={"expert_id": "reviewer"}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "EXPERT_BORROWED"


def test_expert_index_carries_ownership(client):
    """前端要按归属筛人选，接口不给 used_by 就只能硬编码名单。"""
    rows = client.get("/api/experts").json()
    reviewer = next(r for r in rows if r["id"] == "reviewer")
    assert reviewer["used_by"] == ["investment-system"]


def test_set_minister_rejects_expert_from_another_project(client, tmp_path, monkeypatch):
    """别项目专属的人坐进本项目部长位：不在本项目发牌名单里，调用一律 403。"""
    (tmp_path / "08-staffing" / "temp-proj").mkdir(parents=True)
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")
    resp = client.post(
        "/api/projects/temp-proj/depts/rd/minister", json={"expert_id": "reviewer"}
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "EXPERT_BORROWED"


def test_expert_index_carries_ownership(client):
    """前端要按归属筛人选，接口不给 used_by 就只能硬编码名单。"""
    rows = client.get("/api/experts").json()
    reviewer = next(r for r in rows if r["id"] == "reviewer")
    assert reviewer["used_by"] == ["investment-system"]


def test_project_draft_accepts_fixed_ministers(client):
    """固定部长可跨项目任同一部门部长：新建项目默认带入五位部长时草稿能过。"""
    spec = {
        "project": "fixed-ministers-demo",
        "name": "固定部长演示",
        "departments": [
            {"id": "gm", "minister": "reviewer", "experts": []},
            {"id": "general", "minister": "zong-he-bu", "experts": []},
            {"id": "market", "minister": "shi-chang-bo", "experts": []},
            {"id": "product", "minister": "chan-ping-bo", "experts": []},
            {"id": "rd", "minister": "yan-fa-bu", "experts": []},
        ],
        "channels": ["web"],
    }
    result = client.post("/api/projects/draft", json=spec).json()
    assert result["status"] == "DRAFT", result
    cards = [
        d for d in result["plan"]["drafts"]
        if "08-staffing" in d["target"].replace("\\", "/")
    ]
    assert len(cards) == 5
    joined = "".join(d["payload"] for d in cards)
    assert "minister: reviewer" in joined
    assert "minister: yan-fa-bu" in joined


def test_set_minister_allows_fixed_minister_across_projects(client, tmp_path, monkeypatch):
    """reviewer 归属投资项目，但他是总经办固定部长：别的项目设他为总经办部长放行。"""
    (tmp_path / "08-staffing" / "temp-proj").mkdir(parents=True)
    monkeypatch.setattr(gateway.staffing_edit, "STAFFING_ROOT", tmp_path / "08-staffing")
    resp = client.post(
        "/api/projects/temp-proj/depts/gm/minister", json={"expert_id": "reviewer"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["minister"] == "reviewer"

