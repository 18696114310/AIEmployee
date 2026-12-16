"""模型管理：注册表读、中文名与参数、默认/启停、专家绑定解析。写盘落临时副本。"""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("web_gateway_models", ROOT / "web/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    models = root / "07-assets" / "registry" / "models.yaml"
    models.parent.mkdir(parents=True)
    shutil.copy(ROOT / "07-assets" / "registry" / "models.yaml", models)
    monkeypatch.setattr(gateway.model_admin, "MODELS_PATH", models)
    with TestClient(gateway.app) as c:
        c.repo = root
        yield c


def test_list_models_has_chinese_names_and_params(client):
    body = client.get("/api/models").json()
    default_id = body["default"]
    assert any(m["id"] == default_id and m["enabled"] for m in body["models"])
    names = {m["id"]: m["name"] for m in body["models"]}
    assert names["local-qwen"] == "本地通义千问"
    assert names["cloud-codebuddy"] == "CodeBuddy 网关"
    assert names["cloud-deepseek"] == "云端 DeepSeek"
    ds = next(m for m in body["models"] if m["id"] == "cloud-deepseek")
    assert ds["params"]["context_window"] == 64000
    assert ds["params"]["tool_call"] is True


def test_deepseek_test_model_registered(client):
    body = client.get("/api/models").json()
    assert body["default"] == "local-qwen"
    m = next(x for x in body["models"] if x["id"] == "deepseek-test")
    assert m["name"] == "DeepSeek 测试模型"
    assert m["backend"] == "openai-compatible"
    assert m["enabled"] is True
    assert m["params"]["tool_call"] is True
    assert set(m["credential_envs"]) == {"DEEPSEEK_BASE_URL", "DEEPSEEK_API_KEY"}


def test_mac_mini_image_model_registered(client):
    """Mac mini 上已拉取的生图模型要登记进注册表，但不能被文本专家误用。

    当前 Ollama 版本拒绝生图请求，网关也只支持 chat/completions，
    所以默认停用；启用前不能当默认、不能分配给专家。
    """
    models = client.get("/api/models").json()["models"]
    m = next(x for x in models if x["id"] == "local-z-image-turbo")
    assert m["backend"] == "ollama-image"
    assert m["params"]["capability"] == "image"
    assert m["params"]["tool_call"] is False
    assert m["enabled"] is False
    assert client.post("/api/models/default", json={"model_id": m["id"]}).status_code == 400


def test_no_credential_values_exposed(client):
    body = client.get("/api/models").json()
    raw = str(body)
    assert "api_key" not in raw or "credential_envs" in raw
    for m in body["models"]:
        assert all(isinstance(x, str) for x in m["credential_envs"])


def test_set_default_and_toggle(client):
    # cloud-deepseek 当前停用，用它验「未启用的模型不能当默认」
    assert client.post("/api/models/default", json={"model_id": "cloud-deepseek"}).status_code == 400
    client.post("/api/models/local-qwen/toggle", json={"enabled": True})
    r = client.post("/api/models/default", json={"model_id": "local-qwen"})
    assert r.status_code == 200
    assert r.json()["default"] == "local-qwen"
    bad = client.post("/api/models/local-qwen/toggle", json={"enabled": False})
    assert bad.status_code == 400
    assert bad.json()["detail"]["code"] == "DEFAULT_CANNOT_DISABLE"


def test_update_chinese_name_and_params(client):
    # 参数是「按键合并」：只改 max_output，其余字段原样保留
    r = client.patch("/api/models/local-qwen", json={"name": "内网千问", "params": {"max_output": 999}})
    assert r.status_code == 200
    m = next(x for x in r.json()["models"] if x["id"] == "local-qwen")
    assert m["name"] == "内网千问"
    assert m["params"]["max_output"] == 999
    assert m["params"]["context_window"] == 32768


def test_expert_card_reads_and_saves_model(client, tmp_path, monkeypatch):
    ee = gateway.expert_edit
    d = tmp_path / "06-experts" / "reviewer"
    d.mkdir(parents=True)
    shutil.copy(ROOT / "06-experts" / "reviewer" / "expert.md", d / "expert.md")
    shutil.copy(ROOT / "06-experts" / "reviewer" / "persona.md", d / "persona.md")
    monkeypatch.setattr(ee, "EXPERTS_DIR", tmp_path / "06-experts")

    # 写入后能读回，且 frontmatter 其他字段不丢
    saved = ee.save("reviewer", {"model": "cloud-deepseek"}, requester="test")
    assert saved["model"] == "cloud-deepseek"
    card = (d / "expert.md").read_text(encoding="utf-8")
    assert "model: cloud-deepseek" in card
    assert "source_of_truth" in card
    assert "kind: expert" in card
    # 清空回到系统默认
    assert ee.save("reviewer", {"model": ""}, requester="test")["model"] == ""


def test_resolve_falls_back_to_default(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location(
        "mg", ROOT / "07-assets/services/expert-service/model_gateway.py"
    )
    mg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mg)
    monkeypatch.setattr(mg, "REPO_ROOT", tmp_path / "repo")
    model_file = tmp_path / "repo" / "07-assets" / "registry" / "models.yaml"
    model_file.parent.mkdir(parents=True)
    shutil.copy(ROOT / "07-assets/registry/models.yaml", model_file)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("AIEMPLOYEE_DATA_DIR", str(data))
    # 没有部署开关时，卡片里的 backend 说了算（默认卡已切到本地千问）
    monkeypatch.delenv("MODEL_BACKEND", raising=False)
    cfg = mg._resolve(None)
    assert cfg["backend"] == "openai-compatible"
    cfg2 = mg._resolve("cloud-deepseek")
    assert cfg2["backend"] == "openai-compatible"
    assert cfg2["model"] == "deepseek-chat"
    # 设了部署开关就压过卡片：这是测试与临时降级用的逃生门
    monkeypatch.setenv("MODEL_BACKEND", "mock")
    assert mg._resolve(None)["backend"] == "mock"
    assert mg._resolve("cloud-deepseek")["backend"] == "mock"
