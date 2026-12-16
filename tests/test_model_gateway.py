"""模型配置解析与 OpenAI 兼容适配器：DeepSeek 测试卡离线验证。"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_gateway():
    spec = importlib.util.spec_from_file_location(
        "expert_model_gateway", ROOT / "07-assets/services/expert-service/model_gateway.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare(monkeypatch, tmp_path):
    mg = _load_gateway()
    repo = tmp_path / "repo"
    model_file = repo / "07-assets" / "registry" / "models.yaml"
    model_file.parent.mkdir(parents=True)
    shutil.copy(ROOT / "07-assets/registry/models.yaml", model_file)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(mg, "REPO_ROOT", repo)
    monkeypatch.setenv("AIEMPLOYEE_DATA_DIR", str(data))
    monkeypatch.delenv("MODEL_BACKEND", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    return mg, repo, data


class _FakeResponse:
    def __init__(self, status_code: int, body=None):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body, ensure_ascii=False) if body is not None else ""

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class _FakeClient:
    def __init__(self, response: _FakeResponse):
        self.response = response
        self.calls: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        return self.response


def test_deepseek_test_config_defaults_and_env_override(monkeypatch, tmp_path):
    mg, repo, _ = _prepare(monkeypatch, tmp_path)
    cfg = mg._resolve("deepseek-test")
    assert cfg["backend"] == "openai-compatible"
    assert cfg["model"] == "deepseek-chat"
    assert cfg["base_url"] == "https://api.deepseek.com/v1"
    assert cfg["base_url_env"] == "DEEPSEEK_BASE_URL"
    assert cfg["api_key_env"] == "DEEPSEEK_API_KEY"
    assert cfg["api_key"] == ""

    # 专卡专用凭证：DEEPSEEK_API_KEY 为空时不借用其他模型的 MODEL_API_KEY
    monkeypatch.setenv("MODEL_API_KEY", "other-model-key")
    cfg2 = mg._resolve("deepseek-test")
    assert cfg2["api_key"] == ""
    assert "other-model-key" not in repr(mg.resolve_model("deepseek-test", repo_root=repo))

    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://proxy.example.com/v1/")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    cfg3 = mg._resolve("deepseek-test")
    assert cfg3["base_url"] == "https://proxy.example.com/v1"
    assert cfg3["api_key"] == "sk-deepseek-test"
    assert "sk-deepseek-test" not in repr(
        mg.resolve_model("deepseek-test", repo_root=repo)
    )


def test_mock_switch_precedence_kept(monkeypatch, tmp_path):
    mg, _, data = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("MODEL_BACKEND", "mock")
    assert mg._resolve("deepseek-test")["backend"] == "mock"

    (data / "settings.json").write_text('{"mock": false}', encoding="utf-8")
    assert mg._resolve("deepseek-test")["backend"] == "openai-compatible"

    (data / "settings.json").write_text('{"mock": true}', encoding="utf-8")
    assert mg._resolve("deepseek-test")["backend"] == "mock"


def test_deepseek_test_invokes_openai_compatible_endpoint(monkeypatch, tmp_path):
    mg, repo, _ = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    import model_providers as mp

    finding_payload = {
        "conclusion": "通过：测试结论",
        "evidence": ["1. 核查要点一；", "2. 核查要点二；"],
        "confidence": 0.88,
        "proposed_change": {"action": "无需改动", "executed": False},
    }
    response = _FakeResponse(200, {
        "choices": [{
            "message": {
                "content": "",
                "tool_calls": [{
                    "id": "call_1",
                    "function": {
                        "name": "submit_finding",
                        "arguments": json.dumps(finding_payload, ensure_ascii=False),
                    },
                }],
            },
        }],
        "usage": {"prompt_tokens": 12, "completion_tokens": 7},
    })
    fake = _FakeClient(response)
    monkeypatch.setattr(mp.httpx, "AsyncClient", lambda timeout=None: fake)

    finding, usage = asyncio.run(mg.invoke_model(
        "你是审核专家",
        [],
        "核对选题",
        {"article_id": "a1"},
        {"timeout_s": 15, "max_tokens": 256},
        model_id="deepseek-test",
    ))
    assert finding == finding_payload
    assert usage == {"input_tokens": 12, "output_tokens": 7}
    call = fake.calls[0]
    assert call["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-deepseek-test"
    assert call["json"]["model"] == "deepseek-chat"
    assert call["json"]["tool_choice"] == {
        "type": "function", "function": {"name": "submit_finding"}
    }
    assert call["json"]["max_tokens"] == 256
    assert call["json"]["messages"][0] == {"role": "system", "content": "你是审核专家"}
    assert "问题：核对选题" in call["json"]["messages"][1]["content"]
    assert "结论单写法要求" in call["json"]["messages"][1]["content"]


def test_missing_deepseek_key_is_readable_and_no_fallback(monkeypatch, tmp_path):
    mg, _, _ = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("MODEL_API_KEY", "other-model-key")
    import model_providers as mp

    monkeypatch.setattr(
        mp.httpx, "AsyncClient",
        lambda timeout=None: (_ for _ in ()).throw(AssertionError("不应发起请求")),
    )
    with pytest.raises(ValueError) as exc:
        asyncio.run(mg.invoke_model(
            "系统", [], "问题", {}, {"timeout_s": 5}, model_id="deepseek-test"
        ))
    message = str(exc.value)
    assert "DeepSeek 测试模型" in message
    assert "DEEPSEEK_API_KEY" in message
    assert "other-model-key" not in message


def test_upstream_auth_error_is_chinese_and_redacts_key(monkeypatch, tmp_path):
    mg, _, _ = _prepare(monkeypatch, tmp_path)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek-test")
    import model_providers as mp

    fake = _FakeClient(_FakeResponse(401, {
        "error": {"message": "Authentication Fails: invalid key sk-deepseek-test"}
    }))
    monkeypatch.setattr(mp.httpx, "AsyncClient", lambda timeout=None: fake)
    with pytest.raises(ValueError) as exc:
        asyncio.run(mg.invoke_model(
            "系统", [], "问题", {}, {"timeout_s": 5}, model_id="deepseek-test"
        ))
    message = str(exc.value)
    assert "模型「DeepSeek 测试模型」调用失败（HTTP 401）" in message
    assert "API key 无效或未授权" in message
    assert "sk-deepseek-test" not in message
