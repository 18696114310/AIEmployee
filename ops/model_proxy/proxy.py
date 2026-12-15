"""Mac mini 上的模型薄代理：按需加载、单槽排队、空闲卸载。

一台 32GB 的机器装得下一个 14B 文本模型或 12.8GB 生图模型，但同时装两个
就会互相挤 KV cache。这里让模型跟着请求走：谁被点到谁才驻留，别的先卸掉；
同一时刻只放一个请求进模型，后来的人自动等，不排队到超时就直接 429。

队列只有这一层，放在资源旁边；应用服务器那边不要再排队。

- POST /v1/chat/completions     文本模型，OpenAI 兼容，原样转发
- POST /v1/images/generations   生图模型，OpenAI 兼容外壳 + Ollama 生成接口
- GET  /health                  1 秒内返回，区分机器睡着了和推理慢
- GET  /availability            当前驻留模型、排队人数、预计等待
- GET  /v1/models               列出 Ollama 里的模型

环境变量：OLLAMA_BASE_URL、MODEL_KEEP_ALIVE、MODEL_IDLE_UNLOAD_S、
MODEL_MAX_WAITING、MODEL_SWEEP_INTERVAL_S。
"""
from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
KEEP_ALIVE = os.getenv("MODEL_KEEP_ALIVE", "10m")
IDLE_UNLOAD_S = int(os.getenv("MODEL_IDLE_UNLOAD_S", "300"))
MAX_WAITING = int(os.getenv("MODEL_MAX_WAITING", "2"))
SWEEP_INTERVAL_S = int(os.getenv("MODEL_SWEEP_INTERVAL_S", "15"))


class QueueFull(Exception):
    """队伍已经排到头了：再接也是超时，直接拒掉。"""


class Ollama:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(300.0))

    async def close(self) -> None:
        await self.client.aclose()

    async def names(self) -> list[str]:
        r = await self.client.get("/api/ps", timeout=3.0)
        r.raise_for_status()
        return [str(m.get("name") or "") for m in (r.json().get("models") or []) if m.get("name")]

    async def unload(self, name: str) -> None:
        # keep_alive=0 是 Ollama 的卸载语义，不需要真的跑一次生成。
        r = await self.client.post("/api/generate", json={"model": name, "keep_alive": 0})
        r.raise_for_status()

    async def post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        return await self.client.post(path, json=payload)

    async def stream(self, path: str, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        async with self.client.stream("POST", path, json=payload) as r:
            r.raise_for_status()
            async for chunk in r.aiter_bytes():
                yield chunk


class Slot:
    """唯一槽位：同一时刻一个模型在跑，其他请求在这里等（不丢）。"""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.current: str | None = None
        self.waiting = 0
        self.queued = 0
        self.busy = False
        self.last_release = time.monotonic()
        self.avg_s = 0.0
        self.unloads = 0

    async def acquire(self) -> int:
        # 前面有人占着锁也算一位；后面的请求据此知道要等多久。
        ahead = (1 if self.lock.locked() else 0) + self.queued
        self.waiting += 1
        self.queued += 1
        if self.waiting > MAX_WAITING:
            self.waiting -= 1
            self.queued -= 1
            raise QueueFull(f"等待队列已满（最多 {MAX_WAITING} 个）")
        try:
            await self.lock.acquire()
            self.busy = True
            return ahead
        finally:
            self.queued -= 1
            self.waiting -= 1

    def release(self, seconds: float) -> None:
        self.busy = False
        self.last_release = time.monotonic()
        # 只记成功耗时；失败快返会把 ETA 越估越短，误导排队的人。
        if seconds > 0:
            self.avg_s = self.avg_s * 0.7 + seconds * 0.3 if self.avg_s else seconds
        self.lock.release()

    @property
    def idle_s(self) -> float:
        return 0.0 if self.busy else time.monotonic() - self.last_release

    @property
    def eta_s(self) -> float:
        return round(self.avg_s * (self.waiting + 1), 1)

    def snapshot(self) -> dict[str, Any]:
        return {
            "current_model": self.current,
            "busy": self.busy,
            "waiting": self.waiting,
            "idle_s": round(self.idle_s, 1),
            "eta_s": self.eta_s,
            "unloads": self.unloads,
            "keep_alive": KEEP_ALIVE,
            "idle_unload_s": IDLE_UNLOAD_S,
            "max_waiting": MAX_WAITING,
        }


ollama = Ollama(OLLAMA_BASE_URL)
slot = Slot()


async def ensure_loaded(model: str) -> str:
    """把别的模型让位，返回 resident / switched，供响应头说明本次做了什么。"""
    loaded = await ollama.names()
    if model in loaded:
        slot.current = model
        return "resident"
    for name in loaded:
        await ollama.unload(name)
    for _ in range(30):  # 最多等 3 秒，卸载没干净也要往下走，别把请求卡死
        if not await ollama.names():
            break
        await asyncio.sleep(0.1)
    # 本次请求带着 keep_alive 会把新模型拉起来，记账归到它头上；失败路径会清掉。
    slot.current = model
    return "switched"


async def adopt_loaded() -> None:
    """代理重启后 Ollama 里的模型还在，得认领回来，否则空闲卸载永远不触发。"""
    loaded = await ollama.names()
    if not loaded:
        return
    for name in loaded[1:]:
        await ollama.unload(name)
    slot.current = loaded[0]


async def sweep_once() -> None:
    """没人用又过了窗口，就把驻留模型放掉，把内存让回系统。"""
    if slot.busy or slot.lock.locked() or not slot.current:
        return
    if slot.idle_s < IDLE_UNLOAD_S:
        return
    await slot.lock.acquire()
    try:
        # 等锁期间可能刚跑完一个请求，释放时刷新了空闲起点，这里再判一次。
        if slot.idle_s < IDLE_UNLOAD_S or not slot.current:
            return
        name = slot.current
        if name:
            await ollama.unload(name)
            slot.current = None
            slot.unloads += 1
    finally:
        slot.lock.release()


async def sweeper() -> None:
    while True:
        await asyncio.sleep(SWEEP_INTERVAL_S)
        try:
            await sweep_once()
        except Exception:  # 清理失败不能让服务停下来
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        await adopt_loaded()
    except Exception:
        pass  # 启动时 Ollama 没起来也别拦着服务，健康检查会报出来
    task = asyncio.create_task(sweeper())
    try:
        yield
    finally:
        task.cancel()
        await ollama.close()


app = FastAPI(title="AIEmployee 模型资源代理", lifespan=lifespan)


def _headers(action: str, ahead: int) -> dict[str, str]:
    return {"X-Model-Action": action, "X-Queue-Ahead": str(ahead), "X-Model-Eta": str(slot.eta_s)}


def _queue_error(exc: QueueFull) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": str(exc), "type": "queue_full", "code": "QUEUE_FULL"}},
        status_code=429,
        headers={"Retry-After": "30"},
    )


@app.get("/health")
async def health() -> JSONResponse:
    """要快，不能在这里等模型；1 秒探不到就算机器那边暂时不可用。"""
    ok = True
    try:
        await ollama.names()
    except Exception:
        ok = False
    body = {"status": "ok" if ok else "degraded", "ollama": ok, **slot.snapshot()}
    return JSONResponse(body, status_code=200 if ok else 503)


@app.get("/availability")
async def availability() -> JSONResponse:
    return JSONResponse({**slot.snapshot(), "ready": not slot.busy and slot.waiting == 0})


@app.get("/v1/models")
async def models() -> Response:
    r = await ollama.client.get("/api/tags", timeout=3.0)
    return Response(r.content, status_code=r.status_code, media_type="application/json")


@app.post("/v1/chat/completions")
async def chat(request: Request) -> Response:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": {"message": "请求体不是 JSON"}}, status_code=400)
    model = str(body.get("model") or "")
    if not model:
        return JSONResponse({"error": {"message": "缺少 model"}}, status_code=400)
    try:
        ahead = await slot.acquire()
    except QueueFull as exc:
        return _queue_error(exc)
    started = time.monotonic()
    try:
        action = await ensure_loaded(model)
        payload = {**body, "keep_alive": KEEP_ALIVE}
        if body.get("stream"):
            # 流式响应的正文是返回之后才生成的，槽位要一直占到流结束。
            async def streamed() -> AsyncIterator[bytes]:
                try:
                    async for chunk in ollama.stream("/v1/chat/completions", payload):
                        yield chunk
                finally:
                    slot.release(time.monotonic() - started)

            return StreamingResponse(
                streamed(),
                media_type="text/event-stream",
                headers=_headers(action, ahead),
            )
        r = await ollama.post("/v1/chat/completions", payload)
        if r.status_code >= 400:
            if action == "switched":
                slot.current = None
            return Response(r.content, status_code=r.status_code, media_type="application/json", headers=_headers(action, ahead))
        return Response(r.content, status_code=r.status_code, media_type="application/json", headers=_headers(action, ahead))
    except Exception as exc:
        slot.current = None
        return JSONResponse({"error": {"message": str(exc), "type": "upstream_error"}}, status_code=502)
    finally:
        if not body.get("stream"):
            slot.release(time.monotonic() - started)


@app.post("/v1/images/generations")
async def images(request: Request) -> Response:
    """OpenAI 图片接口外壳，里面走 Ollama 的生图接口；生图同样占唯一槽位。"""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": {"message": "请求体不是 JSON"}}, status_code=400)
    prompt = str(body.get("prompt") or "").strip()
    model = str(body.get("model") or "")
    if not prompt or not model:
        return JSONResponse({"error": {"message": "缺少 prompt 或 model"}}, status_code=400)
    size = str(body.get("size") or "1024x1024")
    try:
        width, height = (int(x) for x in size.lower().split("x"))
    except (ValueError, TypeError):
        return JSONResponse({"error": {"message": f"size 格式不对：{size}"}}, status_code=400)

    try:
        ahead = await slot.acquire()
    except QueueFull as exc:
        return _queue_error(exc)
    started = time.monotonic()
    try:
        action = await ensure_loaded(model)
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "width": width,
            "height": height,
            "keep_alive": KEEP_ALIVE,
        }
        for key in ("steps", "seed", "negative_prompt", "cfg_scale"):
            if key in body:
                payload[key] = body[key]
        r = await ollama.post("/api/generate", payload)
        raw = r.json() if r.content else {}
        if r.status_code >= 400 or raw.get("error"):
            message = str(raw.get("error") or r.text[:200] or "生图失败")
            status = 503 if "not currently supported" in message else r.status_code or 502
            if action == "switched":
                slot.current = None
            return JSONResponse(
                {"error": {"message": message, "type": "image_generation_unavailable"}},
                status_code=status,
                headers=_headers(action, ahead),
            )
        data = raw.get("image") or (raw.get("images") or [None])[0]
        if not data:
            slot.current = None
            return JSONResponse(
                {"error": {"message": "模型没有返回图片", "type": "image_missing"}},
                status_code=502,
                headers=_headers(action, ahead),
            )
        if body.get("response_format") == "url":
            item = {"url": data if str(data).startswith("data:") else f"data:image/png;base64,{data}"}
        else:
            item = {"b64_json": data}
        return JSONResponse(
            {"created": int(time.time()), "data": [item]},
            headers=_headers(action, ahead),
        )
    except Exception as exc:
        slot.current = None
        return JSONResponse({"error": {"message": str(exc), "type": "upstream_error"}}, status_code=502)
    finally:
        slot.release(time.monotonic() - started)
