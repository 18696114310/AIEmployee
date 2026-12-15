"""Mac mini 模型代理：按需加载、单槽等待、空闲卸载。

上游 Ollama 全用替身——这里验的是资源调度契约，不是模型推理本身。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("model_proxy", ROOT / "ops" / "model_proxy" / "proxy.py")
proxy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy)


class Reply:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self.payload = payload
        self.status_code = status
        self.content = json.dumps(payload).encode()
        self.text = self.content.decode()

    def json(self) -> dict:
        return self.payload


class FakeOllama:
    def __init__(self, loaded: tuple[str, ...] = (), delay: float = 0.0, reply: dict | None = None, status: int = 200) -> None:
        self.loaded = list(loaded)
        self.delay = delay
        self.reply = reply or {"choices": [{"message": {"content": "ok"}}]}
        self.status = status
        self.unloads: list[str] = []
        self.calls: list[dict] = []
        self.active = 0
        self.peak = 0

    async def names(self) -> list[str]:
        return list(self.loaded)

    async def unload(self, name: str) -> None:
        self.unloads.append(name)
        if name in self.loaded:
            self.loaded.remove(name)

    async def post(self, path: str, payload: dict) -> Reply:
        self.active += 1
        self.peak = max(self.peak, self.active)
        self.calls.append({"path": path, "payload": payload})
        try:
            await asyncio.sleep(self.delay)
            if self.status < 400 and payload.get("model") not in self.loaded:
                self.loaded.append(payload["model"])
            return Reply(self.reply, self.status)
        finally:
            self.active -= 1

    async def stream(self, path: str, payload: dict):
        yield b"data: ok\n\n"

    async def close(self) -> None:
        pass


@pytest.fixture
def fake(monkeypatch):
    upstream = FakeOllama()
    monkeypatch.setattr(proxy, "ollama", upstream)
    monkeypatch.setattr(proxy, "slot", proxy.Slot())
    return upstream


def _chat(model: str = "text-b", stream: bool = False) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": "hi"}], "stream": stream}


async def _post(app, path: str, body: dict) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
        return await client.post(path, json=body)


def test_switch_unloads_the_other_model(fake):
    fake.loaded.append("text-a")
    r = asyncio.run(_post(proxy.app, "/v1/chat/completions", _chat()))
    assert r.status_code == 200
    assert fake.unloads == ["text-a"]
    assert fake.calls[0]["payload"]["keep_alive"] == proxy.KEEP_ALIVE
    assert r.headers["x-model-action"] == "switched"
    assert proxy.slot.current == "text-b"


def test_resident_model_is_not_unloaded(fake):
    fake.loaded.append("text-b")
    r = asyncio.run(_post(proxy.app, "/v1/chat/completions", _chat()))
    assert r.status_code == 200
    assert fake.unloads == []
    assert r.headers["x-model-action"] == "resident"


def test_concurrent_requests_wait_in_one_slot(fake):
    fake.delay = 0.1

    async def two():
        return await asyncio.gather(
            _post(proxy.app, "/v1/chat/completions", _chat("text-a")),
            _post(proxy.app, "/v1/chat/completions", _chat("text-a")),
        )

    results = asyncio.run(two())
    assert all(r.status_code == 200 for r in results)
    assert fake.peak == 1  # 第二个自动等，不是一起挤进模型
    assert sorted(r.headers["x-queue-ahead"] for r in results) == ["0", "1"]


def test_queue_full_rejects_instead_of_endless_wait(fake, monkeypatch):
    monkeypatch.setattr(proxy, "MAX_WAITING", 1)
    held = proxy.slot

    async def run():
        await held.lock.acquire()
        try:
            first = asyncio.create_task(_post(proxy.app, "/v1/chat/completions", _chat()))
            second = asyncio.create_task(_post(proxy.app, "/v1/chat/completions", _chat()))
            await asyncio.sleep(0.05)
            extra = asyncio.create_task(_post(proxy.app, "/v1/chat/completions", _chat()))
            out = await extra
            first.cancel()
            second.cancel()
            return out
        finally:
            held.lock.release()

    r = asyncio.run(run())
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "QUEUE_FULL"


def test_restart_adopts_loaded_model(fake):
    fake.loaded.extend(["text-a", "text-b"])
    asyncio.run(proxy.adopt_loaded())
    assert proxy.slot.current == "text-a"
    assert fake.unloads == ["text-b"]  # 重启后也只留一个驻留模型


def test_idle_model_is_unloaded(fake, monkeypatch):
    monkeypatch.setattr(proxy, "IDLE_UNLOAD_S", 1)
    proxy.slot.current = "text-b"
    proxy.slot.last_release = time.monotonic() - 30
    asyncio.run(proxy.sweep_once())
    assert fake.unloads == ["text-b"]
    assert proxy.slot.current is None
    assert proxy.slot.unloads == 1


def test_busy_model_is_never_unloaded(fake, monkeypatch):
    monkeypatch.setattr(proxy, "IDLE_UNLOAD_S", 1)
    proxy.slot.current = "text-b"
    proxy.slot.busy = True
    proxy.slot.last_release = time.monotonic() - 30
    asyncio.run(proxy.sweep_once())
    assert fake.unloads == []


def test_image_generation_returns_openai_b64(fake):
    fake.reply = {"image": "base64pixels"}
    r = asyncio.run(_post(proxy.app, "/v1/images/generations", {
        "model": "x/z-image-turbo:latest", "prompt": "a cat", "size": "768x1024",
    }))
    assert r.status_code == 200
    assert r.json()["data"][0]["b64_json"] == "base64pixels"
    payload = fake.calls[0]["payload"]
    assert (payload["width"], payload["height"]) == (768, 1024)
    assert payload["keep_alive"] == proxy.KEEP_ALIVE


def test_unsupported_image_engine_reports_503(fake):
    fake.reply = {"error": "image generation models are not currently supported"}
    fake.status = 400
    r = asyncio.run(_post(proxy.app, "/v1/images/generations", {
        "model": "x/z-image-turbo:latest", "prompt": "a cat",
    }))
    assert r.status_code == 503
    assert "not currently supported" in r.json()["error"]["message"]


def test_compose_and_registry_wire_the_proxy():
    """代理要在 compose 里起得来、更新时带上，注册表也要指过去。"""
    import yaml

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert "model-proxy" in services
    assert "model-proxy" in services["updater"]["environment"]["UPDATE_SERVICES"]
    assert "8001" in services["model-proxy"]["expose"]

    models = yaml.safe_load((ROOT / "07-assets" / "registry" / "models.yaml").read_text(encoding="utf-8"))
    for mid in ("local-qwen", "local-z-image-turbo"):
        m = next(x for x in models["models"] if x["id"] == mid)
        assert m["route"]["base_url_env"] == "MODEL_PROXY_BASE_URL"
    assert "MODEL_PROXY_BASE_URL" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_availability_reports_state(fake):
    proxy.slot.current = "text-b"

    async def get():
        transport = httpx.ASGITransport(app=proxy.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://proxy") as client:
            return await client.get("/availability")

    body = asyncio.run(get()).json()
    assert body["current_model"] == "text-b"
    assert body["ready"] is True
    assert body["max_waiting"] == proxy.MAX_WAITING
