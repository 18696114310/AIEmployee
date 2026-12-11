"""专家服务 HTTP 入口。唯一对外入口：鉴权 → 幂等 → 装配 → 模型 → 结论 → 记账。"""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

import assembler
import gate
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


def _expert_model(expert_id: str) -> str | None:
    """专家卡 frontmatter 里的 model；空表示用系统默认。"""
    from config import EXPERTS_DIR
    card = EXPERTS_DIR / expert_id / "expert.md"
    if not card.exists():
        return None
    raw = card.read_text(encoding="utf-8")
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            front = yaml.safe_load(parts[1]) or {}
            return str(front.get("model") or "") or None
    return None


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


def _apply_gate(req: InvestigateRequest, decision: dict[str, Any]) -> None:
    """被拦就记事件并抛 429；软预警只记事件，照常放行。

    拦在 put_pending 之前，所以被拒绝的请求不进幂等账本，稍后重试仍是新的一次。
    """
    if not decision["allow"]:
        ledger.record_gate_event(
            run_id=req.run_id,
            expert=req.expert,
            verdict=decision["verdict"],
            code=decision["code"],
            detail=decision["detail"],
            at=_now(),
            requester=req.requester,
            project=req.requester,
        )
        raise HTTPException(
            429,
            detail={
                "code": decision["code"],
                "rule_id": decision.get("rule_id", ""),
                "message": decision["message"],
                "why": decision["detail"].get("why", ""),
                "value": decision.get("value"),
                "threshold": decision.get("threshold"),
                "retry_after_s": decision["retry_after_s"],
                "usage": decision["usage"],
                "limits": decision["limits"],
            },
            headers={"Retry-After": str(decision["retry_after_s"])},
        )
    if decision.get("verdict") == "soft":
        ledger.record_gate_event(
            run_id=req.run_id,
            expert=req.expert,
            verdict="soft",
            code=decision.get("code") or "GATE_SOFT_TOKEN",
            detail=decision["detail"],
            at=_now(),
            requester=req.requester,
            project=req.requester,
        )


async def _execute(req: InvestigateRequest, entry: dict[str, Any]) -> dict[str, Any]:
    """一次 execution：同 run_id 串行，跨 run_id 并行。"""
    lock = _run_locks.setdefault(req.run_id, asyncio.Lock())
    async with lock:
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

        # 幂等之后、动模型之前：已经跑完的直接返回，不占配额，也不受阈值影响。
        decision = gate.check(
            expert=req.expert,
            project=req.requester,
            requester=req.requester,
            question=req.question,
            context=req.context,
        )
        _apply_gate(req, decision)

        async with _semaphore():
            if existing is None:
                ledger.put_pending(
                    req.run_id,
                    req_hash,
                    req.expert,
                    _now(),
                    requester=req.requester,
                    project=req.requester,
                    fingerprint=decision.get("fingerprint", ""),
                )

            try:
                budget = {**entry.get("budget_default", {}), **req.budget}
                system, tools = assembler.assemble(req.expert, req.question, req.requester)
                payload, usage = await invoke_model(
                    system, tools, req.question, req.context, budget,
                    model_id=_expert_model(req.expert),
                )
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
