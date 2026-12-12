"""专家服务 HTTP 入口。唯一对外入口：鉴权 → 幂等 → 装配 → 模型 → 结论 → 记账。"""
from __future__ import annotations

import asyncio
import importlib.util
import os
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse

import assembler
import gate
import ledger
import positions
import staffing
from config import concurrency_limit, load_provision
from model_gateway import invoke_model
from schemas import ErrorResult, FindingResult, InvestigateRequest
from tools import execute_tool, validate_finding

def _load_task_queue() -> Any:
    """任务系统在另一个目录，按文件位置加载。

    直接 import queue 会被标准库的 queue 顶掉，所以显式指定模块名与路径。
    """
    path = Path(__file__).resolve().parent.parent / "task-system" / "queue.py"
    if not path.exists():
        return None
    spec = importlib.util.spec_from_file_location("expert_service_task_queue", path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@asynccontextmanager
async def lifespan(app: FastAPI):
    ledger.init_db()
    queue = _load_task_queue()
    if queue is not None:
        try:
            queue.init_db()
        except Exception:
            # 任务库不可用不该拖垮专家服务：结论照常返回，只是少了复核入口。
            pass
    yield


app = FastAPI(title="one-company expert-service", version="1.0.0", lifespan=lifespan)

_gate: asyncio.Semaphore | None = None
_run_locks: dict[str, list[Any]] = {}
_background: dict[str, asyncio.Task] = {}


def _project_of(req: InvestigateRequest) -> str:
    """这次调研算哪个项目的。没写就是调用方自己的项目。"""
    return (req.project or req.requester).strip()


def _requester_by_key(api_key: str) -> dict[str, Any]:
    """反查钥匙属于谁。读结论的接口没有 requester 字段，只能从钥匙认人。"""
    if api_key:
        for entry in load_provision().get("requesters", []):
            expected = os.getenv(entry.get("api_key_env", ""), "")
            if expected and api_key == expected:
                return entry
    raise HTTPException(
        401, detail={"code": "REQUESTER_UNAUTHORIZED", "message": "调用方未授权"}
    )


def _lock_for(key: str) -> asyncio.Lock:
    """同一个 run_id 串行，不同 run_id 并行。引用计数，用完就还回去。"""
    entry = _run_locks.get(key)
    if entry is None:
        entry = [asyncio.Lock(), 0]
        _run_locks[key] = entry
    entry[1] += 1
    return entry[0]


def _release(key: str, lock: asyncio.Lock) -> None:
    entry = _run_locks.get(key)
    if not entry or entry[0] is not lock:
        return
    entry[1] -= 1
    if entry[1] <= 0:
        _run_locks.pop(key, None)


def _token_cap(budget: dict[str, Any], decision: dict[str, Any]) -> int:
    """调用方声明的上限与闸门剩余额度取小；0 表示不设限。"""
    caps = [int(budget.get("max_tokens") or 0), gate.remaining_tokens(decision)]
    caps = [n for n in caps if n > 0]
    return min(caps) if caps else 0


def _error_payload(req: InvestigateRequest, exc: Exception) -> dict[str, Any]:
    """异步链路里抛出来的错也要有回执，否则调用方只能一直等。"""
    code = "MODEL_ERROR"
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict) and detail.get("code"):
        code = str(detail["code"])
    return ErrorResult(run_id=req.run_id, expert=req.expert, error_code=code).model_dump()


def _open_review(
    req: InvestigateRequest, card: dict[str, Any] | None, payload: dict[str, Any]
) -> str:
    """置信度低于岗位复核线时开一条待复核任务，让部长看得见、认领得了。"""
    if not card:
        return ""
    try:
        line = float(card.get("review_below") or 0)
    except (TypeError, ValueError):
        line = 0.0
    confidence = payload.get("confidence")
    if line <= 0 or not isinstance(confidence, (int, float)) or confidence >= line:
        return ""
    queue = _load_task_queue()
    if queue is None:
        return ""
    task_id = f"review-{req.requester}-{req.run_id}"
    try:
        queue.create_review_task(
            task_id=task_id,
            project=_project_of(req),
            title=f"{card.get('name') or card.get('id')}：置信度 {confidence} 低于复核线 {line}",
            acceptance=list(card.get("acceptance") or []),
            expert=req.expert,
            run_id=req.run_id,
        )
    except Exception:
        return ""
    return task_id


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
    project = _project_of(req)
    projects = entry.get("allowed_projects", [])
    if projects and project not in projects and "all" not in projects:
        raise HTTPException(403, detail={"code": "PROJECT_NOT_ALLOWED", "message": "项目不在授权范围"})
    # 编制是第二道门：项目建了在岗卡就核，没建卡的老项目按原样放行。
    people = staffing.roster(project)
    if people and req.expert not in people:
        raise HTTPException(
            403,
            detail={
                "code": "EXPERT_NOT_IN_STAFFING",
                "message": f"{req.expert} 不在 {project} 的编制里",
            },
        )
    # 可选收紧：只允许在声明过的环节被调用。不写即不限制，老调用方不受影响。
    stages = entry.get("allowed_stages") or []
    if stages and req.stage and req.stage not in stages:
        raise HTTPException(403, detail={"code": "STAGE_NOT_ALLOWED", "message": "该环节不在授权范围"})


def _check_position(req: InvestigateRequest) -> dict[str, Any] | None:
    """带岗位就核岗位卡：卡在、环节对得上、专家一致、部门坐得对。"""
    if not req.position:
        if req.stage:
            _error(req.run_id, "POSITION_REQUIRED", 400)
        return None
    card = positions.get(req.position)
    if card is None:
        _error(req.run_id, "POSITION_UNKNOWN", 404)
    declared_stage = str(card.get("stage") or "")
    if declared_stage:
        actual_stage = req.stage or str((req.context.get("task") or {}).get("stage") or "")
        if not positions.stage_matches(declared_stage, actual_stage):
            _error(req.run_id, "STAGE_NOT_ALLOWED", 403)
    declared_expert = str(card.get("expert") or "")
    if declared_expert and declared_expert != req.expert:
        _error(req.run_id, "POSITION_EXPERT_MISMATCH", 403)
    # 岗位写了部门，就核这个人是不是坐在那个部门里。
    dept = str(card.get("dept") or "")
    if dept:
        project = str(card.get("project") or "") or _project_of(req)
        seated = staffing.experts_of(project, dept)
        if seated and req.expert not in seated:
            _error(req.run_id, "POSITION_DEPT_MISMATCH", 403)
    return card


def _question_for(req: InvestigateRequest, card: dict[str, Any] | None) -> str:
    """业务给了问题就用它的；没给就用岗位卡的模板渲染——问法不落在业务系统里。"""
    given = (req.question or "").strip()
    if given:
        return given
    template = str((card or {}).get("question_template") or "")
    if not template:
        _error(req.run_id, "QUESTION_REQUIRED", 400)
    rendered = positions.render(
        template,
        {
            "payload": req.context.get("payload") or {},
            "event": req.context.get("event") or {},
            "task": req.context.get("task") or {},
            "context": req.context,
        },
    ).strip()
    if not rendered:
        _error(req.run_id, "QUESTION_REQUIRED", 400)
    return rendered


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


def _hash_input(req: InvestigateRequest) -> dict[str, Any]:
    """新增字段为空时不进哈希：老调用方的 run_id 重放不会突然报 409。"""
    payload = req.model_dump()
    for key in ("position", "stage", "project"):
        if not payload.get(key):
            payload.pop(key, None)
    return payload


async def _execute(req: InvestigateRequest, entry: dict[str, Any]) -> dict[str, Any]:
    """一次 execution：同 run_id 串行，跨 run_id 并行。"""
    # 锁与在途登记都按「调用方 + run_id」分开，两个项目同名单号互不排队。
    key = f"{req.requester}:{req.run_id}"
    lock = _lock_for(key)
    try:
        async with lock:
            req_hash = ledger.request_hash(_hash_input(req))
            existing = ledger.get(req.run_id, req.requester)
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
            # 问法先定下来：它既进闸门的指纹，也进装配与模型，三处必须是同一句话。
            card = _check_position(req)
            question = _question_for(req, card)
            project = _project_of(req)
            decision = gate.check(
                expert=req.expert,
                project=project,
                requester=req.requester,
                question=question,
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
                        project=project,
                        fingerprint=decision.get("fingerprint", ""),
                        position=req.position,
                        stage=req.stage,
                    )

                try:
                    budget = {**entry.get("budget_default", {}), **req.budget}
                    budget["max_tokens"] = _token_cap(budget, decision)
                    system, tools = assembler.assemble(req.expert, question, project)
                    payload, usage = await invoke_model(
                        system, tools, question, req.context, budget,
                        model_id=_expert_model(req.expert),
                    )
                    code = validate_finding(payload)
                    if code:
                        # 校验不通过也是终结状态：不落账本，这笔会永远停在 pending。
                        ledger.put_error(req.run_id, code, _now(), requester=req.requester)
                        _error(req.run_id, code)
                    review_task = _open_review(req, card, payload)
                    result = FindingResult(
                        run_id=req.run_id,
                        expert=req.expert,
                        conclusion=payload["conclusion"],
                        evidence=payload["evidence"],
                        confidence=payload["confidence"],
                        proposed_change=payload["proposed_change"],
                        usage=usage,
                        status="ok",
                        review_task_id=review_task,
                    ).model_dump()
                    ledger.put_result(req.run_id, result, usage, _now(), requester=req.requester)
                    return result
                except HTTPException:
                    raise
                except Exception as exc:
                    ledger.put_error(req.run_id, "MODEL_ERROR", _now(), requester=req.requester)
                    _error(req.run_id, f"MODEL_ERROR: {exc}", 502)
    finally:
        _release(key, lock)


@app.post("/investigate")
async def investigate(
    req: InvestigateRequest, x_api_key: str = Header(default="", alias="X-API-Key")
) -> Any:
    entry = _authorize(req.requester, x_api_key)
    key = f"{req.requester}:{req.run_id}"
    # 新项目要求带岗位：问法与放行规则住在卡里，不跟着接入方代码走。
    if entry.get("require_position") and not req.position:
        _error(req.run_id, "POSITION_REQUIRED", 400)
    _check_scope(entry, req)
    _check_card(req.expert)
    # 岗位与问法在动模型之前核，避免一个不存在的位子白烧一次 token。
    card = _check_position(req)
    # 异步模式也要在这里核：进了后台再报错，调用方只拿到 202，永远等不到结论。
    _question_for(req, card)

    existing = ledger.get(req.run_id, req.requester)
    if existing and existing.get("status") in ("ok", "error"):
        return await _execute(req, entry)

    if req.mode == "async":
        task = asyncio.create_task(_execute(req, entry))
        _background[key] = task

        async def deliver() -> None:
            try:
                result = await task
            except Exception as exc:  # noqa: BLE001 丢给回调，不让调用方空等
                result = _error_payload(req, exc)
            finally:
                _background.pop(key, None)
            if req.callback_url:
                await _callback(req.callback_url, result)

        asyncio.create_task(deliver())
        return JSONResponse(
            status_code=202,
            content={"run_id": req.run_id, "status": "accepted"},
            headers={"X-Run-Id": req.run_id},
        )

    result = await _execute(req, entry)
    # 带 run_id 回去：客户端超时后能凭它补查，不必重试一次重跑。
    return JSONResponse(content=result, headers={"X-Run-Id": req.run_id})


@app.get("/investigate/{run_id}")
async def get_result(
    run_id: str, x_api_key: str = Header(default="", alias="X-API-Key")
) -> Any:
    """补查结论。按钥匙认人，只返回自己发起的那些。"""
    entry = _requester_by_key(x_api_key)
    record = ledger.get(run_id, str(entry.get("id") or ""))
    if record is None:
        raise HTTPException(404, detail={"code": "RUN_ID_UNKNOWN", "message": "没有这次调研"})
    headers = {"X-Run-Id": run_id}
    if record.get("status") == "pending":
        return JSONResponse(
            status_code=202, content={"run_id": run_id, "status": "pending"}, headers=headers
        )
    if record.get("status") == "error":
        return JSONResponse(
            content=ErrorResult(
                run_id=run_id, expert=record.get("expert", ""), error_code=record.get("error_code", "")
            ).model_dump(),
            headers=headers,
        )
    return JSONResponse(content=record["result_json"], headers=headers)


@app.get("/positions")
async def list_positions() -> Any:
    """岗位目录。不带 question_template：问法属于本仓定义，不广播。"""
    return {"positions": positions.summary()}


@app.get("/positions/{position_id}")
async def get_position(position_id: str) -> Any:
    card = positions.get(position_id)
    if card is None:
        raise HTTPException(404, detail={"code": "POSITION_UNKNOWN", "message": "没有这个岗位"})
    return card


@app.get("/health")
async def health() -> Any:
    """SDK 启动自检用：版本、专家是否在册、岗位是否可读、账本能否打开。"""
    from config import EXPERTS_DIR

    experts = (
        sorted(p.name for p in EXPERTS_DIR.iterdir() if (p / "expert.md").exists())
        if EXPERTS_DIR.exists()
        else []
    )
    try:
        ledger.init_db()
        db_ok = True
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "version": app.version,
        "experts": experts,
        "positions": [item["id"] for item in positions.summary()],
        "db": "ok" if db_ok else "error",
    }
