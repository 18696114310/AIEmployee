"""专家服务 HTTP 入口。唯一对外入口：鉴权 → 幂等 → 装配 → 模型 → 结论 → 记账。"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

import assembler
import ledger
from config import concurrency_limit, load_provision
from model_gateway import invoke_model
from schemas import ErrorResult, FindingResult, InvestigateRequest
from tools import execute_tool, validate_finding

@asynccontextmanager
async def lifespan(app: FastAPI):
    ledger.init_db()
    yield


app = FastAPI(title="one-company expert-service", version="1.0.0", lifespan=lifespan)

_gate: asyncio.Semaphore | None = None
_run_locks: dict[str, asyncio.Lock] = {}
_background: dict[str, asyncio.Task] = {}


def _semaphore() -> asyncio.Semaphore:
    global _gate
    if _gate is None:
        _gate = asyncio.Semaphore(concurrency_limit())
    return _gate


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _authorize(requester: str, api_key: str) -> dict[str, Any]:
    for entry in load_provision().get("requesters", []):
        if entry.get("id") != requester:
            continue
        env_name = entry.get("api_key_env", "")
        expected = os.getenv(env_name, "")
        if expected and api_key == expected:
            return entry
        break
    raise HTTPException(401, detail={"code": "REQUESTER_UNAUTHORIZED", "message": "调用方未授权"})


def _check_scope(entry: dict[str, Any], req: InvestigateRequest) -> None:
    if req.expert not in entry.get("allowed_experts", []):
        raise HTTPException(403, detail={"code": "EXPERT_NOT_ALLOWED", "message": "该专家不在授权范围"})
    projects = entry.get("allowed_projects", [])
    if projects and req.requester not in projects and "all" not in projects:
        raise HTTPException(403, detail={"code": "PROJECT_NOT_ALLOWED", "message": "项目不在授权范围"})


def _check_card(expert: str) -> None:
    if not (assembler.EXPERTS_DIR / expert / "expert.md").exists():
        raise HTTPException(404, detail={"code": "EXPERT_CARD_MISSING", "message": "专家卡不存在"})


def _error(run_id: str, code: str, status: int = 400) -> None:
    raise HTTPException(status_code=status, detail={"code": code, "message": code})


async def _callback(url: str, payload: dict[str, Any]) -> None:
    """回调失败重试三次；设计稿未定次数，这里按最小可用实现。"""
    for delay in (0, 0.5, 1.0):
        if delay:
            await asyncio.sleep(delay)
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
            return
        except Exception:
            continue


async def _execute(req: InvestigateRequest, entry: dict[str, Any]) -> dict[str, Any]:
    """一次 execution：同 run_id 串行，跨 run_id 并行。"""
    lock = _run_locks.setdefault(req.run_id, asyncio.Lock())
    async with lock, _semaphore():
        req_hash = ledger.request_hash(req.model_dump())
        existing = ledger.get(req.run_id)
        if existing and existing.get("request_hash") != req_hash:
            _error(req.run_id, "RUN_ID_CONFLICT", 409)
        if existing and existing.get("status") in ("ok", "error"):
            if existing.get("result_json"):
                return existing["result_json"]
            return ErrorResult(
                run_id=req.run_id,
                expert=req.expert,
                error_code=existing.get("error_code", "MODEL_ERROR"),
            ).model_dump()
        if existing is None:
            ledger.put_pending(req.run_id, req_hash, req.expert, _now())

        try:
            budget = {**entry.get("budget_default", {}), **req.budget}
            system, tools = assembler.assemble(req.expert, req.question, req.requester)
            payload, usage = await invoke_model(system, tools, req.question, req.context, budget)
            code = validate_finding(payload)
            if code:
                _error(req.run_id, code)
            result = FindingResult(
                run_id=req.run_id,
                expert=req.expert,
                conclusion=payload["conclusion"],
                evidence=payload["evidence"],
                confidence=payload["confidence"],
                proposed_change=payload["proposed_change"],
                usage=usage,
                status="ok",
            ).model_dump()
            ledger.put_result(req.run_id, result, usage, _now())
            return result
        except HTTPException:
            raise
        except Exception as exc:
            ledger.put_error(req.run_id, "MODEL_ERROR", _now())
            _error(req.run_id, f"MODEL_ERROR: {exc}", 502)


@app.post("/investigate")
async def investigate(
    req: InvestigateRequest, x_api_key: str = Header(default="", alias="X-API-Key")
) -> Any:
    entry = _authorize(req.requester, x_api_key)
    _check_scope(entry, req)
    _check_card(req.expert)

    existing = ledger.get(req.run_id)
    if existing and existing.get("status") in ("ok", "error"):
        return await _execute(req, entry)

    if req.mode == "async":
        task = asyncio.create_task(_execute(req, entry))
        _background[req.run_id] = task

        async def deliver() -> None:
            try:
                result = await task
                if req.callback_url:
                    await _callback(req.callback_url, result)
            finally:
                _background.pop(req.run_id, None)

        asyncio.create_task(deliver())
        return JSONResponse(status_code=202, content={"run_id": req.run_id, "status": "accepted"})

    return await _execute(req, entry)


@app.get("/investigate/{run_id}")
async def get_result(run_id: str) -> Any:
    record = ledger.get(run_id)
    if record is None:
        raise HTTPException(404, detail={"code": "RUN_ID_UNKNOWN", "message": "没有这次调研"})
    if record.get("status") == "pending":
        return JSONResponse(status_code=202, content={"run_id": run_id, "status": "pending"})
    if record.get("status") == "error":
        return ErrorResult(
            run_id=run_id, expert=record.get("expert", ""), error_code=record.get("error_code", "")
        ).model_dump()
    return record["result_json"]
