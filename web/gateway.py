"""Web 网关：静态托管 + 项目维度只读查询 + 转发 /investigate。密钥只在服务端。"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
TASK_SYSTEM_DIR = REPO_ROOT / "07-assets" / "services" / "task-system"
GOVERNANCE_DIR = REPO_ROOT / "07-assets" / "services" / "governance"
EXPERT_SERVICE_DIR = REPO_ROOT / "07-assets" / "services" / "expert-service"
for extra in (TASK_SYSTEM_DIR, GOVERNANCE_DIR, EXPERT_SERVICE_DIR):
    if str(extra) not in sys.path:
        sys.path.append(str(extra))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


task_queue = _load("web_task_queue", TASK_SYSTEM_DIR / "queue.py")
flows = _load("web_flows", TASK_SYSTEM_DIR / "flows.py")
triggers = _load("web_triggers", TASK_SYSTEM_DIR / "triggers.py")
automation = _load("web_automation", TASK_SYSTEM_DIR / "automations.py")
import gate  # noqa: E402  闸门与账本用真模块，和专家服务共享同一份数据
import ledger  # noqa: E402

TOOLS_DIR = REPO_ROOT / "07-assets" / "tools"
BOOTSTRAP_DIR = TOOLS_DIR / "project-bootstrap"
ASSET_ADD_DIR = TOOLS_DIR / "asset-add"
for extra in (BOOTSTRAP_DIR, ASSET_ADD_DIR, GOVERNANCE_DIR):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))
bootstrap = _load("web_bootstrap", BOOTSTRAP_DIR / "bootstrap.py")
asset_add = _load("web_asset_add", ASSET_ADD_DIR / "asset_add.py")
write_channel = _load("web_write_channel", GOVERNANCE_DIR / "write_channel.py")
asset_guard = _load("web_asset_guard", GOVERNANCE_DIR / "asset_guard.py")
department_defs = _load("web_departments", GOVERNANCE_DIR / "departments.py")
expert_edit = _load("web_expert_edit", WEB_DIR / "expert_edit.py")
model_admin = _load("web_model_admin", WEB_DIR / "model_admin.py")
staffing_edit = _load("web_staffing_edit", WEB_DIR / "staffing_edit.py")
assessment = _load("web_assessment", WEB_DIR / "assessment.py")
release = _load("web_release", WEB_DIR / "release.py")  # 版本形态：镜像看仓库，源码看 git
seed = _load("web_seed", WEB_DIR / "seed.py")  # 定义层补种：卷里的老部署看不到仓库新加的东西

EXPERT_SERVICE_URL = os.getenv("EXPERT_SERVICE_URL", "http://127.0.0.1:8765").rstrip("/")
API_KEY_ENV = "INVESTMENT_SYSTEM_API_KEY"
REQUESTER = "investment-system"
WEB_OPERATOR = "web-console"  # 网页上的人工操作，审计里要和调用方分开
DUTY = {
    "minister": {"label": "部长 · 管人", "scope": "排班 · 上岗 · 考核 · 要人", "limit": "不接具体任务"},
    "expert": {"label": "专家 · 做事", "scope": "交付 · 自检", "limit": "不给自己排班"},
}

AUTOMATION_TICK_S = max(5.0, float(os.getenv("AUTOMATION_TICK_S", "15") or 15))


async def _automation_loop() -> None:
    """SOP 定时任务循环：每轮检查到期规则并新建流程；异常不拖垮 web 服务。"""
    await asyncio.sleep(2)
    while True:
        try:
            await asyncio.to_thread(automation.run_due)
        except Exception:
            pass
        await asyncio.sleep(AUTOMATION_TICK_S)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = None
    if os.getenv("AUTOMATION_ENABLED", "1").lower() not in ("0", "false", "off"):
        task = asyncio.create_task(_automation_loop())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except BaseException:
                pass


app = FastAPI(title="one-company web-gateway", version="2.0.0", lifespan=_lifespan)
release.VERSION_FALLBACK = app.version

# 启动先补种一次：命名卷只会在第一次创建时拷镜像内容，之后仓库里新加的项目、
# 专家卡、编制、岗位卡都不会自己出现。补完再对外服务，专家服务读同一份卷。
seed.apply_and_log()

@app.middleware("http")
async def no_cache(request, call_next):
    """页面与静态资源一律不缓存，避免改版后浏览器仍吃旧的 app.js。"""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _projects() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for card in sorted((REPO_ROOT / "10-projects").glob("*/service.yaml")):
        spec = _yaml(card)
        pid = spec.get("id", card.parent.name)
        out.append(
            {
                "id": pid,
                "name": spec.get("name", pid),
                "departments": spec.get("departments", []),
                "channels": spec.get("channels", []),
                "status": spec.get("status", ""),
            }
        )
    return out


def _staffing(project_id: str) -> list[dict[str, Any]]:
    root = REPO_ROOT / "08-staffing" / project_id
    out: list[dict[str, Any]] = []
    for card in sorted(root.glob("*.yaml")):
        spec = _yaml(card)
        if spec.get("project") != project_id:
            continue
        out.append(
            {
                "dept": spec.get("dept", card.stem),
                "minister": spec.get("minister", ""),
                "experts": list(spec.get("experts") or []),
                "status": spec.get("status", ""),
            }
        )
    return out


def _section(raw: str, title: str) -> str:
    """取 markdown 二级标题下的正文，压成一段。"""
    marker = f"## {title}"
    if marker not in raw:
        return ""
    body = raw.split(marker, 1)[1].split("\n## ", 1)[0]
    lines = [ln.strip() for ln in body.strip().splitlines() if ln.strip()]
    return " ".join(lines)


def _persona(expert_id: str) -> dict[str, Any]:
    """人格卡：常驻标记 + 正文。之前接口从来没读过它。"""
    path = REPO_ROOT / "06-experts" / expert_id / "persona.md"
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8")
    front: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            front = yaml.safe_load(parts[1]) or {}
            body = parts[2]
    paragraphs = [p.strip() for p in body.strip().split("\n\n") if p.strip()]
    return {
        "always_on": bool(front.get("always_on")),
        "body": "\n\n".join(paragraphs),
    }


def _registry_assets() -> list[dict[str, Any]]:
    spec = _yaml(REPO_ROOT / "07-assets" / "registry" / "registry.yaml")
    return [a for a in (spec.get("assets") or []) if a.get("id")]


def _sop_steps(sop_path: str) -> list[dict[str, Any]]:
    """解析 SOP 正文里的步骤表。只有带 | step | expert | 表的 SOP 才有这一步。"""
    path = REPO_ROOT / sop_path / "SOP.md"
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    header: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not header:
            header = [c.lower() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells if c):
            continue
        if "expert" not in header or "step" not in header:
            continue
        try:
            step = int(cells[header.index("step")])
        except (ValueError, IndexError):
            continue
        idx = header.index("expert")
        expert = cells[idx].strip() if idx < len(cells) else ""
        if expert:
            rows.append({"step": step, "expert": expert})
    return rows


def _assets_for(expert_id: str) -> dict[str, list[dict[str, Any]]]:
    """反查这个专家名下挂什么资产。

    两种关系分开标：归属（registry 的 used_by 直接点他）和参与第 N 步（SOP 步骤表点他）。
    只按 used_by 查，nav-audit 会从三个专家名下全部漏掉。
    """
    groups: dict[str, list[dict[str, Any]]] = {
        "skill": [],
        "memory": [],
        "sop": [],
        "tool": [],
    }
    for asset in _registry_assets():
        kind = str(asset.get("kind", ""))
        if kind not in groups:
            continue
        used_by = [str(x) for x in (asset.get("used_by") or [])]
        item: dict[str, Any] = {
            "id": str(asset["id"]),
            "name": str(asset.get("name") or asset["id"]),
            "version": str(asset.get("version", "")),
            "scope": [str(x) for x in (asset.get("scope") or [])],
            "tags": [str(x) for x in (asset.get("tags") or [])],
            "via": "owner" if expert_id in used_by else "",
            "shared": len(used_by),
            "step": None,
        }
        if kind == "sop" and not item["via"]:
            for row in _sop_steps(str(asset.get("path", ""))):
                if row["expert"] == expert_id:
                    item["via"] = "step"
                    item["step"] = row["step"]
                    break
        if item["via"]:
            groups[kind].append(item)
    for items in groups.values():
        items.sort(key=lambda x: (x["step"] or 0, x["id"]))
    return groups


def _minister_departments(project_id: str) -> dict[str, list[str]]:
    """一个人可能兼管多个部门，前端要标出来，否则部长行会无故出现两次。"""
    out: dict[str, list[str]] = {}
    for dept in _staffing(project_id):
        if dept.get("minister"):
            out.setdefault(dept["minister"], []).append(dept["dept"])
    return out


def _flow_done(project_id: str) -> dict[str, int]:
    """按专家统计他完成的流程步数。部长的「裁决」取这个口径。

    operator 记的是人工操作者（Owner），不是部长本人，拿它当部长指标会造假。
    """
    try:
        return flows.done_by_expert(project_id)
    except Exception:  # noqa: BLE001  流程库不可用不该拖垮在岗页
        return {}


def _assessment_summary(project_id: str, expert_id: str) -> dict[str, Any]:
    """在岗卡上的考核分摘要。算分失败不影响在岗页其余信息。"""
    try:
        sc = assessment.score(project_id, expert_id)
        return {
            "final": sc["final"],
            "baseline": sc["baseline"],
            "source": sc["final_source"],
        }
    except Exception:  # noqa: BLE001
        return {"final": None, "baseline": None, "source": "none"}


def _expert_card(expert_id: str, full: bool = True) -> dict[str, Any]:
    path = REPO_ROOT / "06-experts" / expert_id / "expert.md"
    raw = path.read_text(encoding="utf-8") if path.exists() else ""
    front: dict[str, Any] = {}
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            front = yaml.safe_load(parts[1]) or {}
    card: dict[str, Any] = {
        "id": expert_id,
        "name": front.get("name", expert_id),
        "expertise": list(front.get("expertise") or []),
        "dutyText": _section(raw, "职责"),
        "boundary": _section(raw, "边界"),
        # 停用不等于离岗：座位、资产归属、历史都留着，只是在岗页默认不显示。
        "retired": str(front.get("status") or "active") == "retired",
        "model": str(front.get("model") or ""),
        # 归属项目：部长/专家人选按它筛，别项目的人不列进候选。
        "used_by": [str(x).strip() for x in (front.get("used_by") or []) if str(x).strip()],
    }
    if full:
        persona = _persona(expert_id)
        if persona:
            card["persona"] = persona
    return card


def _db_rows(path: Path, sql: str) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql)]
        except sqlite3.OperationalError:
            return []


def _executions() -> list[dict[str, Any]]:
    return _db_rows(
        task_queue.data_dir() / "execution.sqlite3",
        "SELECT run_id, status, expert, result_json, usage_json, created_at FROM executions",
    )


def _tasks() -> list[dict[str, Any]]:
    return _db_rows(
        task_queue.db_path(),
        "SELECT id, title, status, worker, severity, project, created_at, updated_at FROM tasks ORDER BY created_at DESC",
    )


def _metrics() -> dict[str, dict[str, Any]]:
    """按 expert/worker 聚合 KPI 与实时状态。没有埋点的指标如实标未采集。"""
    stats: dict[str, dict[str, Any]] = {}
    today = datetime.now(timezone.utc).date().isoformat()

    def slot(key: str) -> dict[str, Any]:
        return stats.setdefault(
            key,
            {
                "calls": 0,
                "today_calls": 0,
                "delivered": 0,
                "confidence": [],
                "tokens": 0,
                "busy_task": None,
                "busy_run": None,
            },
        )

    for row in _executions():
        s = slot(row["expert"])
        if row["status"] == "ok":
            s["calls"] += 1
            if str(row["created_at"]).startswith(today):
                s["today_calls"] += 1
            if row.get("result_json"):
                try:
                    conf = json.loads(row["result_json"]).get("confidence")
                    if isinstance(conf, (int, float)):
                        s["confidence"].append(float(conf))
                except (ValueError, TypeError):
                    pass
            if row.get("usage_json"):
                try:
                    usage = json.loads(row["usage_json"])
                    s["tokens"] += int(usage.get("input_tokens") or 0) + int(
                        usage.get("output_tokens") or 0
                    )
                except (ValueError, TypeError):
                    pass
        if row["status"] == "pending" and not s["busy_run"]:
            s["busy_run"] = row["run_id"]

    for row in _tasks():
        worker = row.get("worker")
        if not worker:
            continue
        s = slot(worker)
        if row["status"] == "completed":
            s["delivered"] += 1
        if row["status"] == "in_progress" and not s["busy_task"]:
            s["busy_task"] = {"id": row["id"], "title": row["title"]}

    return stats


def _kpi(expert_id: str, stats: dict[str, dict[str, Any]]) -> dict[str, Any]:
    raw = stats.get(expert_id, {})
    conf = raw.get("confidence", [])
    return {
        "delivered": raw.get("delivered", 0),
        "calls": raw.get("calls", 0),
        "today_calls": raw.get("today_calls", 0),
        "confidence": round(sum(conf) / len(conf), 2) if conf else None,
        "tokens": raw.get("tokens", 0),
        "adoption": None,
        "hit_rate": None,
    }


def _audit(project_id: str) -> list[dict[str, Any]]:
    path = task_queue.data_dir() / "audit.log"
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        target = str(record.get("target", ""))
        requester = str(record.get("requester", ""))
        if project_id in target or requester == project_id:
            out.append(record)
    return out


def _requester_for_project(project: str) -> dict[str, Any]:
    """按流程所属项目找调用方：优先 id 等于项目，其次 allowed_projects 包含项目。"""
    prov = _yaml(REPO_ROOT / "provision.yaml")
    entries = prov.get("requesters") or []
    if project:
        for entry in entries:
            if str(entry.get("id")) == project:
                return entry
        for entry in entries:
            if project in [str(x) for x in (entry.get("allowed_projects") or [])]:
                return entry
    for entry in entries:
        if str(entry.get("id")) == REQUESTER:
            return entry
    return {}


def _flow_position(project: str, expert: str) -> dict[str, str] | None:
    """项目要求带岗位时，按项目 + 专家找一张岗位卡；找不到返回 None。"""
    entry = _requester_for_project(project)
    if not entry.get("require_position"):
        return None
    for card in sorted((REPO_ROOT / "07-assets" / "positions").glob("*.yaml")):
        spec = _yaml(card)
        if str(spec.get("project") or "") == project and str(spec.get("expert") or "") == expert:
            return {"position": str(spec.get("id") or card.stem), "stage": str(spec.get("stage") or "")}
    return None


async def _call_expert(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """转发到专家服务：按所属项目选调用方与密钥，服务端注入。返回 (状态码, 响应体)。"""
    forward = dict(payload)
    project = str(payload.get("project") or "")
    entry = _requester_for_project(project) if project else _requester_for_project("")
    forward["requester"] = str(entry.get("id") or REQUESTER)
    forward.setdefault("mode", "sync")
    api_key_env = str(entry.get("api_key_env") or API_KEY_ENV)
    api_key = os.getenv(api_key_env, "")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{EXPERT_SERVICE_URL}/investigate",
                json=forward,
                headers={"X-API-Key": api_key},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            502, detail={"code": "EXPERT_SERVICE_UNAVAILABLE", "message": str(exc)}
        )
    return resp.status_code, resp.json()


@app.post("/api/investigate")
async def investigate(request: Request) -> Any:
    """浏览器只发问题；requester 由网关固定，密钥由网关注入。"""
    body = await request.json()
    payload: dict[str, Any] = {
        key: body[key]
        for key in ("run_id", "expert", "question", "context", "mode", "budget")
        if key in body
    }
    status, data = await _call_expert(payload)
    return JSONResponse(status_code=status, content=data)


@app.get("/api/projects")
def list_projects() -> list[dict[str, Any]]:
    """项目列表。每个项目带在岗专家与部长数、正在任务数。"""
    stats = _metrics()
    result: list[dict[str, Any]] = []
    for project in _projects():
        staffing = _staffing(project["id"])
        experts = [d["minister"] for d in staffing if d["minister"]] + [
            e for d in staffing for e in d["experts"]
        ]
        busy = sum(
            1
            for e in experts
            if stats.get(e, {}).get("busy_task") or stats.get(e, {}).get("busy_run")
        )
        result.append({**project, "staff": len(experts), "busy": busy})
    return result


@app.get("/api/projects/{project_id}")
def project_detail(project_id: str) -> dict[str, Any]:
    """项目详情：编制、KPI 聚合、实时状态。"""
    project = next((p for p in _projects() if p["id"] == project_id), None)
    if project is None:
        raise HTTPException(404, detail={"code": "PROJECT_NOT_FOUND"})
    stats = _metrics()
    staffing = _staffing(project_id)
    experts = [d["minister"] for d in staffing if d["minister"]] + [
        e for d in staffing for e in d["experts"]
    ]
    summary = {
        "departments": len(staffing),
        "staff": len(experts),
        "busy": sum(
            1
            for e in experts
            if stats.get(e, {}).get("busy_task") or stats.get(e, {}).get("busy_run")
        ),
        "today_calls": sum(_kpi(e, stats)["today_calls"] for e in experts),
    }
    return {**project, "summary": summary, "staffing": staffing}


@app.get("/api/projects/{project_id}/staff")
def project_staff(project_id: str) -> list[dict[str, Any]]:
    """项目在岗人员：部长与专家、职责 + KPI + 实时状态。"""
    if not any(p["id"] == project_id for p in _projects()):
        raise HTTPException(404, detail={"code": "PROJECT_NOT_FOUND"})
    stats = _metrics()
    flow_done = _flow_done(project_id)
    minister_of = _minister_departments(project_id)
    out: list[dict[str, Any]] = []
    for dept in _staffing(project_id):
        def build(expert_id: str, role: str) -> dict[str, Any]:
            raw = stats.get(expert_id, {})
            task = raw.get("busy_task")
            run = raw.get("busy_run")
            status = "busy" if (task or run) else ("off" if dept["status"] != "active" else "idle")
            card: dict[str, Any] = {
                **_expert_card(expert_id),
                "dept": dept["dept"],
                "role": role,
                "duty": DUTY[role],
                "status": status,
                "current": task or ({"id": run, "title": "模型调研"} if run else None),
                "kpi": _kpi(expert_id, stats),
                "assets": _assets_for(expert_id),
                "flow": {"done": int(flow_done.get(expert_id, 0))},
                "assessment": _assessment_summary(project_id, expert_id),
            }
            if role == "minister":
                card["managed"] = len(dept["experts"])
                card["also_dept"] = [
                    d for d in minister_of.get(expert_id, []) if d != dept["dept"]
                ]
            return card

        out.append(
            {
                "dept": dept["dept"],
                "status": dept["status"],
                "minister": build(dept["minister"], "minister") if dept["minister"] else None,
                "experts": [build(e, "expert") for e in dept["experts"]],
            }
        )
    return out


@app.get("/api/projects/{project_id}/investigations")
def project_investigations(project_id: str) -> list[dict[str, Any]]:
    """项目调研记录，按该项目在岗专家过滤。"""
    experts = {
        d["minister"] for d in _staffing(project_id) if d["minister"]
    } | {e for d in _staffing(project_id) for e in d["experts"]}
    out: list[dict[str, Any]] = []
    for row in _executions():
        if row["expert"] not in experts:
            continue
        conclusion = ""
        confidence = None
        evidence: list[str] = []
        proposed: dict[str, Any] = {}
        if row.get("result_json"):
            try:
                result = json.loads(row["result_json"])
                conclusion = str(result.get("conclusion", ""))
                confidence = result.get("confidence")
                evidence = [str(x) for x in (result.get("evidence") or [])]
                proposed = result.get("proposed_change") or {}
            except (ValueError, TypeError):
                pass
        out.append(
            {
                "run_id": row["run_id"],
                "expert": row["expert"],
                "status": row["status"],
                "conclusion": conclusion,
                "confidence": confidence,
                "evidence": evidence,
                "proposed_change": proposed,
                "created_at": row["created_at"],
            }
        )
    return sorted(out, key=lambda r: str(r["created_at"]), reverse=True)


@app.get("/api/projects/{project_id}/tasks")
def project_tasks(project_id: str) -> list[dict[str, Any]]:
    return [task for task in _tasks() if task.get("project") == project_id]


@app.get("/api/projects/{project_id}/audit")
def project_audit(project_id: str) -> list[dict[str, Any]]:
    return _audit(project_id)


@app.get("/api/tasks")
def list_tasks() -> list[dict[str, Any]]:
    """兼容旧页面：全部任务。"""
    return _tasks()


@app.post("/api/tasks/claim")
def claim(body: dict[str, Any]) -> dict[str, Any]:
    receipt = task_queue.claim(body.get("worker", ""))
    return receipt or {"status": "empty"}


@app.post("/api/tasks/{task_id}/complete")
def complete(task_id: str, body: dict[str, Any]) -> dict[str, Any]:
    ok = task_queue.complete(
        task_id,
        {
            "artifact": body.get("artifact", ""),
            "self_check": body.get("self_check", "pass"),
        },
    )
    return {"status": "ok" if ok else "failed"}


@app.post("/api/tasks/{task_id}/review")
def review(task_id: str, body: dict[str, Any]) -> dict[str, Any]:
    ok = task_queue.review(task_id, body.get("decision", ""), body.get("comment", ""))
    return {"status": "ok" if ok else "failed"}


@app.get("/api/staffing")
def staffing() -> list[dict[str, Any]]:
    """兼容旧接口：只读项目卡与在岗卡。"""
    return [
        {**project, "staffing": _staffing(project["id"])} for project in _projects()
    ]


@app.get("/api/audit")
def audit() -> list[dict[str, Any]]:
    """兼容旧接口：全部审计。"""
    path = task_queue.data_dir() / "audit.log"
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records




@app.get("/api/catalog")
def catalog() -> dict[str, Any]:
    """接入项目可用的人员、通道、部门清单。只读。"""
    experts = []
    for card in sorted((REPO_ROOT / "06-experts").glob("*/expert.md")):
        experts.append(_expert_card(card.parent.name, full=False))
    interfaces = _yaml(REPO_ROOT / "interfaces.yaml")
    return {
        "experts": experts,
        "channels": [i.get("id") for i in interfaces.get("interfaces", []) if i.get("id")],
        # departments 只给 id，保持旧调用方可用；department_defs 给 id/name/role，
        # 前端按它渲染部门名，不再各自维护一份中文名常量。
        "departments": bootstrap.DEPARTMENTS,
        "department_defs": department_defs.load(),
    }


@app.post("/api/projects/draft")
def project_draft(spec: dict[str, Any]) -> dict[str, Any]:
    """预览项目落盘草稿，不写盘。"""
    return bootstrap.bootstrap_spec(spec, apply=False, create_dir=True)


@app.post("/api/projects/apply")
def project_apply(body: dict[str, Any]) -> dict[str, Any]:
    """Owner 回编号后才落盘：先登记授权，再写服务卡与在岗卡。"""
    spec = body.get("spec") or {}
    authorization = str(body.get("authorization", "")).strip()
    if not authorization:
        raise HTTPException(400, detail={"code": "AUTHORIZATION_REQUIRED"})
    project = str(spec.get("project", "")).strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", project):
        raise HTTPException(400, detail={"code": "PROJECT_ID_MISMATCH"})
    preview = bootstrap.bootstrap_spec(spec, apply=False, create_dir=True)
    if preview.get("status") != "DRAFT":
        raise HTTPException(400, detail=preview)
    # 授权 pattern 从草稿的真实落点推导，避免与写盘路径脱节。
    for draft in preview["plan"]["drafts"]:
        target = draft["target"]
        for root in ("10-projects", "08-staffing"):
            marker = f"{root}{os.sep}{project}"
            if marker in target:
                write_channel.authorize(authorization, str(Path(target).parent))
                break
        else:
            write_channel.authorize(authorization, str(Path(target).with_suffix("")))
    result = bootstrap.bootstrap_spec(
        spec, apply=True, authorization=authorization, create_dir=True
    )
    if result["status"] != "applied":
        raise HTTPException(400, detail=result)
    return result


def _expert_display_name(expert_id: str) -> str:
    """专家的中文显示名（给人读、可改）；id 是英文编号（给系统用）。"""
    card = REPO_ROOT / "06-experts" / expert_id / "expert.md"
    if not card.exists():
        return expert_id
    raw = card.read_text(encoding="utf-8")
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            front = yaml.safe_load(parts[1]) or {}
            return str(front.get("name") or expert_id)
    return expert_id


@app.get("/api/assets")
def list_assets() -> list[dict[str, Any]]:
    """资产池清单：五类资产 + 全部磁盘专家。

    登记过的专家按 registry 出；磁盘上有但未登记的也补进来（registered=false），
    这样没排班、没登记的专家在资产页一样看得见。name 是中文显示名，给人读。
    """
    registry = _yaml(REPO_ROOT / "07-assets" / "registry" / "registry.yaml")
    assets = list(registry.get("assets", []))
    registered = {str(a.get("id")) for a in assets if a.get("kind") == "expert"}

    for a in assets:
        if a.get("kind") == "expert":
            a["name"] = _expert_display_name(str(a.get("id")))
            a["registered"] = True

    for card in sorted((REPO_ROOT / "06-experts").glob("*/expert.md")):
        eid = card.parent.name
        if eid in registered:
            continue
        raw = card.read_text(encoding="utf-8")
        front: dict[str, Any] = {}
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) >= 3:
                front = yaml.safe_load(parts[1]) or {}
        assets.append({
            "id": eid,
            "kind": "expert",
            "name": str(front.get("name") or eid),
            "version": str(front.get("version") or "—"),
            "path": f"06-experts/{eid}",
            "used_by": list(front.get("used_by") or []),
            "always_on": bool(front.get("always_on")),
            "registered": False,
        })
    return assets


@app.post("/api/assets/suggest-id")
def asset_suggest_id(body: dict[str, Any]) -> dict[str, Any]:
    """中文名转拼音 id：给表单实时预填用，不落盘。"""
    return asset_add.suggest_id(str(body.get("name", "")))


@app.post("/api/assets/validate")
def asset_validate(body: dict[str, Any]) -> dict[str, Any]:
    """机器起草资产编号与草稿，不落盘。"""
    return asset_add.validate(
        str(body.get("kind", "")),
        str(body.get("name", "")),
        list(body.get("scope") or []),
        asset_id=str(body.get("asset_id") or ""),
    )


@app.post("/api/assets/simulate")
def asset_simulate(body: dict[str, Any]) -> dict[str, Any]:
    """反查影响面，不落盘。"""
    return asset_add.simulate(str(body.get("id", "")))


@app.post("/api/assets/deploy")
def asset_deploy(body: dict[str, Any]) -> dict[str, Any]:
    """Owner 回编号后才写盘。"""
    plan = body.get("plan") or {}
    authorization = str(body.get("authorization", "")).strip()
    if not authorization or not plan.get("target"):
        raise HTTPException(400, detail={"code": "AUTHORIZATION_REQUIRED"})
    # 卡、人格、注册表是三次独立写入，必须逐一登记授权。
    # 过去只登记卡，注册表那次被 write_guarded 拒掉，前端却显示"部署成功"。
    targets = [str(plan["target"])]
    targets.extend(
        str(f["target"]) for f in (plan.get("extra_files") or []) if f.get("target")
    )
    targets.append(str(plan.get("registry_target") or asset_add.REGISTRY_PATH))
    for target in dict.fromkeys(targets):
        write_channel.authorize(authorization, target)
    return asset_add.deploy_plan(plan, authorization)


@app.get("/api/assets/{asset_id}/impact")
def asset_impact(asset_id: str) -> dict[str, Any]:
    """资产影响面：只读。编辑或删除前看谁还引用它。"""
    return asset_guard.inspect(asset_id)


@app.post("/api/assets/delete")
def asset_delete(body: dict[str, Any]) -> dict[str, Any]:
    """删除未使用的资产：Owner 回编号后，删文件并从注册表移除，全程留审计。"""
    asset_id = str(body.get("id") or "").strip()
    authorization = str(body.get("authorization") or "").strip()
    if not asset_id:
        raise HTTPException(400, detail={"code": "ASSET_ID_REQUIRED", "message": "缺少资产编号"})
    if not authorization:
        raise HTTPException(400, detail={"code": "AUTHORIZATION_REQUIRED", "message": "缺少授权编号"})
    plan = asset_add.delete_plan(asset_id)
    if plan.get("status") != "PASS":
        raise HTTPException(400, detail={"code": plan.get("code") or "DELETE_FAILED", "message": plan.get("message") or ""})
    write_channel.authorize(authorization, plan["target"])
    write_channel.authorize(authorization, plan["registry_target"])
    result = asset_add.delete_asset(asset_id, authorization)
    if result.get("status") != "deleted":
        raise HTTPException(400, detail={"code": result.get("code") or "DELETE_FAILED", "message": result.get("message") or ""})
    return result


@app.get("/api/sops")
def list_sops() -> list[dict[str, Any]]:
    """SOP 菜单：给人看的步骤表，只读。"""
    return flows.list_sops()


@app.post("/api/flows")
def create_flow(body: dict[str, Any]) -> dict[str, Any]:
    """建流程：只建记录和步骤，第 1 步待派，不自动跑。"""
    run_id = str(body.get("run_id", "")).strip()
    project = str(body.get("project", "")).strip() or REQUESTER
    sop_id = str(body.get("sop_id", "")).strip()
    title = str(body.get("title", "")).strip()
    context = body.get("context") or {}
    operator = str(body.get("operator", "")).strip() or "Owner"
    if not sop_id:
        raise HTTPException(400, detail={"code": "SOP_REQUIRED"})
    result = flows.create_flow(run_id, project, sop_id, context, operator, title=title)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return result


@app.get("/api/projects/{project_id}/flows")
def project_flows(project_id: str) -> list[dict[str, Any]]:
    return flows.list_flows(project_id)


@app.get("/api/flows/{run_id}")
def get_flow(run_id: str) -> dict[str, Any]:
    flow = flows.get_flow(run_id)
    if flow is None:
        raise HTTPException(404, detail={"code": "RUN_ID_UNKNOWN"})
    flow["events"] = flows.flow_events(run_id)
    return flow


@app.post("/api/flows/{run_id}/dispatch")
async def dispatch_step(run_id: str, body: dict[str, Any]) -> Any:
    """人点派单：把一步包成 /investigate 调模型，结论写回步骤。"""
    step = int(body.get("step", 0))
    expert = str(body.get("expert", "")).strip()
    operator = str(body.get("operator", "")).strip() or "Owner"
    payload, code = flows.pending_dispatch(run_id, step, expert)
    if code:
        raise HTTPException(409 if code == "ALREADY_DISPATCHED" else 400, detail={"code": code})
    flow_row = flows.get_flow(run_id) or {}
    project = str(flow_row.get("project") or "")
    payload["project"] = project
    entry = _requester_for_project(project)
    if entry.get("require_position"):
        slot = _flow_position(project, str(payload.get("expert") or ""))
        if not slot:
            raise HTTPException(
                400,
                detail={
                    "code": "POSITION_UNKNOWN",
                    "message": f"项目 {project} 没有为专家 {payload.get('expert')} 配置岗位卡",
                },
            )
        payload.update(slot)
    definition_hash = str(payload.pop("definition_hash", "") or "")
    attempt = flows.begin_attempt(run_id, step)
    if not attempt:
        raise HTTPException(409, detail={"code": "ALREADY_DISPATCHED"})
    payload["run_id"] = flows.step_run_id(run_id, step, attempt)
    status, finding = await _call_expert(payload)
    if status == 429:
        # 闸门拦下的原样透出：人要知道是哪条阈值、多久能再试。
        raise HTTPException(429, detail=finding.get("detail") or {"code": "GATE_BLOCKED"})
    if status != 200 or finding.get("status") != "ok":
        raise HTTPException(502, detail={"code": "DISPATCH_FAILED", "detail": finding})
    ok = flows.record_dispatch(
        run_id, step, payload["expert"], finding, operator, definition_hash=definition_hash
    )
    if not ok:
        raise HTTPException(409, detail={"code": "ALREADY_DISPATCHED"})
    return get_flow(run_id)


@app.post("/api/flows/{run_id}/advance")
def advance_flow(run_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """人看完结论点推进：下一步解锁，末步结案。"""
    step = int(body.get("step", 0))
    operator = str(body.get("operator", "")).strip() or "Owner"
    result = flows.advance(run_id, step, operator)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return result


@app.post("/api/flows/{run_id}/rollback")
def rollback_flow(run_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """回退到指定步骤（也用于重试前的重置），清空本步及后续结论。"""
    step = int(body.get("step", 0))
    operator = str(body.get("operator", "")).strip() or "Owner"
    action = str(body.get("action", "rollback") or "rollback")
    result = flows.rollback(run_id, step, operator, action=action)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return get_flow(run_id)


@app.post("/api/flows/{run_id}/skip")
def skip_flow_step(run_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """跳过当前待派步骤，不调用模型。"""
    step = int(body.get("step", 0))
    operator = str(body.get("operator", "")).strip() or "Owner"
    result = flows.skip_step(run_id, step, operator)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return get_flow(run_id)


@app.post("/api/flows/{run_id}/reopen")
def reopen_flow(run_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """重新打开已结案流程，保留已有步骤结果。"""
    operator = str(body.get("operator", "")).strip() or "Owner"
    result = flows.reopen(run_id, operator)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return get_flow(run_id)


@app.post("/api/flows/{run_id}/close")
def close_flow(run_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """人主动结案（提前终止），留痕。"""
    operator = str(body.get("operator", "")).strip() or "Owner"
    result = flows.close_flow(run_id, operator)
    if result.get("status") == "FAIL":
        raise HTTPException(400, detail=result)
    return result


# ---------- SOP 自动化（第一版：按 cron 定时新建流程） ----------


@app.get("/api/projects/{project_id}/automations")
def project_automations(project_id: str) -> list[dict[str, Any]]:
    return automation.list_automations(project_id)


@app.get("/api/automations/context-template")
def automation_context_template(project: str = "", sop_id: str = "") -> dict[str, Any]:
    return automation.get_context_template(project, sop_id)


@app.post("/api/automations")
def create_automation(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return automation.create_automation(
            project=str(body.get("project", "")).strip(),
            name=str(body.get("name", "")).strip(),
            sop_id=str(body.get("sop_id", "")).strip(),
            cron=str(body.get("cron", "")).strip(),
            context=body.get("context", {}),
            enabled=bool(body.get("enabled", True)),
            operator=str(body.get("operator", "")).strip() or WEB_OPERATOR,
        )
    except automation.AutomationError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.patch("/api/automations/{automation_id}")
def update_automation(automation_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return automation.update_automation(
            automation_id, body, operator=str(body.get("operator", "")).strip() or WEB_OPERATOR
        )
    except automation.AutomationError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/automations/{automation_id}/toggle")
def toggle_automation(automation_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return automation.set_enabled(
            automation_id,
            bool(body.get("enabled")),
            operator=str(body.get("operator", "")).strip() or WEB_OPERATOR,
        )
    except automation.AutomationError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/automations/{automation_id}/run")
def run_automation(automation_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return automation.run_now(
            automation_id, operator=str(body.get("operator", "")).strip() or WEB_OPERATOR
        )
    except automation.AutomationError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.delete("/api/automations/{automation_id}")
def delete_automation(automation_id: str) -> dict[str, Any]:
    if not automation.delete_automation(automation_id):
        raise HTTPException(404, detail={"code": "AUTOMATION_NOT_FOUND", "message": "自动化任务不存在"})
    return {"status": "ok"}


# ---------- 闸门与触发 ----------


def _staff_ids(project_id: str) -> list[str]:
    ids: list[str] = []
    for dept in _staffing(project_id):
        if dept["minister"]:
            ids.append(dept["minister"])
        ids.extend(dept["experts"])
    return sorted(set(ids))


@app.get("/api/projects/{project_id}/gates")
def project_gates(project_id: str) -> dict[str, Any]:
    """闸门面板：在岗专家的用量与阈值、当前状态、最近被拦流水。只读。"""
    if not any(p["id"] == project_id for p in _projects()):
        raise HTTPException(404, detail={"code": "PROJECT_NOT_FOUND"})
    experts: list[dict[str, Any]] = []
    for expert_id in _staff_ids(project_id):
        snap = gate.snapshot(expert_id, project=project_id, requester=REQUESTER)
        snap["name"] = _expert_card(expert_id)["name"]
        experts.append(snap)
    events = ledger.list_gate_events(limit=40, project=project_id)
    return {
        "experts": experts,
        "events": events,
        "counts": {
            "breaker": sum(1 for e in experts if e["state"] == "breaker"),
            "soft": sum(1 for e in experts if e["state"] == "soft"),
            "blocked": sum(1 for e in events if e["verdict"] in ("hard", "breaker")),
            "warned": sum(1 for e in events if e["verdict"] == "soft"),
        },
    }


@app.get("/api/gates/rules")
def gate_rules(expert: str = "", project: str = "") -> dict[str, Any]:
    """规则清单与生效阈值。只读：页面靠它画规则表，草稿在前端做。"""
    spec = gate.load_gates()
    limits_spec = gate.load_limits()
    project_id = project or REQUESTER
    payload: dict[str, Any] = {
        "enabled": bool(spec.get("enabled", True)),
        "rules": spec.get("rules") or [],
        "windows": list(gate.WINDOWS),
        "metrics": gate.METRICS,
        "ops": {key: value[1] for key, value in gate.OPS.items()},
        "verdicts": list(gate.VERDICTS),
        "limits": limits_spec,
    }
    if expert:
        payload["views"] = gate.rule_view(expert, project_id, REQUESTER)
        payload["effective"] = gate.effective_limits(expert, project_id, REQUESTER)
        payload["scope"] = {"expert": expert, "project": project_id}
    else:
        payload["views"] = []
        payload["effective"] = gate.effective_limits_from(limits_spec, "", "", "")
    return payload


@app.post("/api/gates/validate")
def gate_validate(body: dict[str, Any]) -> dict[str, Any]:
    """校验规则草案，不落盘。"""
    return gate.validate_rules(list(body.get("rules") or []))


@app.post("/api/gates/simulate")
def gate_simulate(body: dict[str, Any]) -> dict[str, Any]:
    """按近 N 小时真实用量重放草案，告诉人会多拦几次。不落盘。"""
    rules_in = body.get("rules")
    limits_in = body.get("limits")
    hours = int(body.get("hours") or 24)
    result = gate.simulate(rules_in, limits_in, hours=hours)
    if rules_in is not None:
        result["validation"] = gate.validate_rules(list(rules_in))
    if limits_in is not None:
        _, errors = gate.clean_limits(limits_in)
        result["limit_errors"] = errors
    return result


@app.post("/api/gates/apply")
def gate_apply(body: dict[str, Any]) -> dict[str, Any]:
    """Owner 回编号后才写盘。reason 必填，改动连同操作人一起进审计。"""
    authorization = str(body.get("authorization", "")).strip()
    reason = str(body.get("reason", "")).strip()
    operator = str(body.get("operator", "")).strip() or "Owner"
    rules_in = body.get("rules")
    limits_in = body.get("limits")
    if not authorization:
        raise HTTPException(400, detail={"code": "AUTHORIZATION_REQUIRED"})
    if not reason:
        raise HTTPException(400, detail={"code": "REASON_REQUIRED"})
    if rules_in is None and limits_in is None:
        raise HTTPException(400, detail={"code": "NOTHING_TO_APPLY"})

    files: list[tuple[Path, str]] = []
    if rules_in is not None:
        verdict = gate.validate_rules(list(rules_in))
        if not verdict["ok"]:
            raise HTTPException(400, detail={"code": "RULES_INVALID", "errors": verdict["errors"]})
        files.append((gate.GATES_PATH, gate.render_rules_yaml(list(rules_in))))
    if limits_in is not None:
        cleaned, errors = gate.clean_limits(limits_in)
        if errors:
            raise HTTPException(400, detail={"code": "LIMITS_INVALID", "errors": errors})
        files.append((gate.LIMITS_PATH, gate.render_limits_yaml(cleaned)))

    written: list[dict[str, Any]] = []
    for path, payload in files:
        write_channel.authorize(authorization, str(path))
        outcome = write_channel.write_guarded(
            {
                "target": str(path),
                "payload": payload,
                "risk": "high",
                "requester": REQUESTER,
                "authorization": authorization,
                "extra": {"operator": operator, "reason": reason, "kind": "gate_rule"},
            }
        )
        try:
            label = str(path.relative_to(REPO_ROOT))
        except ValueError:
            label = str(path)
        written.append({**outcome, "file": label})
    ok = all(item["status"] == "committed" for item in written)
    return {"status": "committed" if ok else "FAILED", "files": written}


@app.get("/api/triggers")
def list_triggers() -> dict[str, Any]:
    """触发规则清单与上一次结果。只读。"""
    return triggers.list_triggers()


@app.post("/api/triggers/run")
async def run_triggers() -> dict[str, Any]:
    """手动跑一次到期检查。总开关关着时只回报，不派单。"""
    return await triggers.run_due(dispatch=_call_expert)


@app.get("/api/experts")
def list_experts() -> list[dict[str, Any]]:
    """专家名单：id、姓名、状态。新建与资产挂载的下拉用它。"""
    return expert_edit.experts_index()


@app.get("/api/experts/{expert_id}")
def expert_detail(expert_id: str) -> dict[str, Any]:
    """一位专家的可编辑字段：姓名、能力、职责/输入/输出/边界、人格。"""
    try:
        return expert_edit.load(expert_id)
    except expert_edit.EditError as exc:
        raise HTTPException(404, detail={"code": exc.code, "message": exc.message}) from exc


@app.patch("/api/experts/{expert_id}")
def expert_save(expert_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """改卡与人格。低风险写入：免授权编号，但审计逐条记。"""
    try:
        return expert_edit.save(expert_id, body, requester=WEB_OPERATOR)
    except expert_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/experts")
def expert_create(body: dict[str, Any]) -> dict[str, Any]:
    """新建专家：写卡 + 人格 + 注册表登记。排班仍由项目配置决定。"""
    try:
        return expert_edit.create(body, requester=WEB_OPERATOR)
    except expert_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/experts/{expert_id}/status")
def expert_status(expert_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """停用或恢复。只改卡上的状态，座位与资产归属一律不动。"""
    try:
        return expert_edit.set_status(
            expert_id, str(body.get("status") or ""), requester=WEB_OPERATOR
        )
    except expert_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/experts/{expert_id}/assets")
def expert_bind_asset(expert_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """专家抽屉里勾选/摘掉一项资产，改注册表上的 used_by。"""
    asset_id = str(body.get("asset_id") or "").strip()
    if not asset_id:
        raise HTTPException(400, detail={"code": "ASSET_ID_REQUIRED"})
    try:
        used_by = expert_edit.bind_asset(
            expert_id, asset_id, bool(body.get("on", True)), requester=WEB_OPERATOR
        )
    except expert_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc
    return {"asset_id": asset_id, "used_by": used_by}


@app.post("/api/assets/{asset_id}/used_by")
def asset_set_used_by(asset_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """资产池里直接改归属列表，和抽屉勾选写的是同一处。"""
    used_by = body.get("used_by")
    if not isinstance(used_by, list):
        raise HTTPException(400, detail={"code": "USED_BY_INVALID"})
    try:
        clean = expert_edit.set_asset_used_by(
            asset_id, used_by, requester=WEB_OPERATOR
        )
    except expert_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc
    return {"asset_id": asset_id, "used_by": clean}



@app.get("/api/models")
def models_list() -> dict[str, Any]:
    """模型注册表：中文名 + 关键参数，供人类选型。不暴露任何凭证。"""
    return model_admin.list_models()


@app.patch("/api/models/{model_id}")
def model_update(model_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return model_admin.update(model_id, body, requester=WEB_OPERATOR)
    except model_admin.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/models/{model_id}/toggle")
def model_toggle(model_id: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return model_admin.toggle(model_id, bool(body.get("enabled")), requester=WEB_OPERATOR)
    except model_admin.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/models/default")
def model_default(body: dict[str, Any]) -> dict[str, Any]:
    try:
        return model_admin.set_default(str(body.get("model_id") or ""), requester=WEB_OPERATOR)
    except model_admin.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc




@app.post("/api/projects/{project_id}/depts/{dept}/minister")
def dept_set_minister(project_id: str, dept: str, body: dict[str, Any]) -> dict[str, Any]:
    """更换部门部长。新人选若是本部门在岗专家，会自动从专家列摘掉。"""
    expert_id = str(body.get("expert_id") or "").strip()
    if not expert_id:
        raise HTTPException(400, detail={"code": "EXPERT_ID_REQUIRED"})
    try:
        return staffing_edit.set_minister(project_id, dept, expert_id, requester=WEB_OPERATOR)
    except staffing_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/projects/{project_id}/depts/{dept}/experts")
def dept_add_expert(project_id: str, dept: str, body: dict[str, Any]) -> dict[str, Any]:
    """给部门加一个专家座位（部长行下方的「+ 添加专家」入口）。"""
    expert_id = str(body.get("expert_id") or "").strip()
    if not expert_id:
        raise HTTPException(400, detail={"code": "EXPERT_ID_REQUIRED"})
    try:
        return staffing_edit.add_expert(project_id, dept, expert_id, requester=WEB_OPERATOR)
    except staffing_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.delete("/api/projects/{project_id}/depts/{dept}/experts/{expert_id}")
def dept_remove_expert(project_id: str, dept: str, expert_id: str) -> dict[str, Any]:
    """从部门摘掉一个专家座位。人和资产都留着，只是不在本部门上岗。"""
    try:
        return staffing_edit.remove_expert(project_id, dept, expert_id, requester=WEB_OPERATOR)
    except staffing_edit.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.get("/api/assessment/config")
def assessment_config() -> dict[str, Any]:
    """考核口径：权重、目标、扣分。给人看当前用什么规则算分。"""
    try:
        return assessment.load_config()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, detail={"code": "ASSESSMENT_CONFIG_ERROR", "message": str(exc)}) from exc


@app.get("/api/projects/{project_id}/assessment")
def assessment_list(project_id: str) -> list[dict[str, Any]]:
    """项目全员考核分：在岗的部长与专家各一条，按部门顺序。"""
    if not any(p["id"] == project_id for p in _projects()):
        raise HTTPException(404, detail={"code": "PROJECT_NOT_FOUND"})
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for dept in _staffing(project_id):
        ids = ([dept["minister"]] if dept["minister"] else []) + list(dept["experts"])
        for expert_id in ids:
            if not expert_id or expert_id in seen:
                continue
            seen.add(expert_id)
            is_minister = expert_id == dept["minister"]
            try:
                sc = assessment.score(project_id, expert_id)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(500, detail={"code": "ASSESSMENT_ERROR", "message": str(exc)}) from exc
            out.append({
                "expert": expert_id,
                "name": _expert_card(expert_id, full=False)["name"],
                "dept": dept["dept"],
                "role": "minister" if is_minister else "expert",
                # 部长管人、不接任务，不参与交付考核；不是 0 分，是不适用。
                "final": None if is_minister else sc["final"],
                "baseline": None if is_minister else sc["baseline"],
                "source": "not_applicable" if is_minister else sc["final_source"],
            })
    return out


@app.get("/api/projects/{project_id}/assessment/{expert_id}")
def assessment_detail(project_id: str, expert_id: str) -> dict[str, Any]:
    """一位专家的分数明细：基线三项、覆盖值、覆盖历史。"""
    try:
        return assessment.score(project_id, expert_id, with_history=True)
    except assessment.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, detail={"code": "ASSESSMENT_ERROR", "message": str(exc)}) from exc


@app.post("/api/projects/{project_id}/assessment/{expert_id}/override")
def assessment_override(project_id: str, expert_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """部长手动覆盖自动分。必须给分、理由、署部长名，三条都进审计。"""
    try:
        return assessment.override_score(
            project_id,
            expert_id,
            body.get("score"),
            str(body.get("reason") or ""),
            str(body.get("by") or ""),
            requester=WEB_OPERATOR,
        )
    except assessment.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


@app.post("/api/projects/{project_id}/assessment/{expert_id}/override/clear")
def assessment_clear_override(project_id: str, expert_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """撤销覆盖，回到自动基线；撤销本身也留痕。"""
    try:
        return assessment.clear_override(
            project_id, expert_id, str(body.get("by") or ""), requester=WEB_OPERATOR
        )
    except assessment.EditError as exc:
        raise HTTPException(400, detail={"code": exc.code, "message": exc.message}) from exc


# ---------- 设置：版本与常规信息 ----------
# 形态判断在 release.py：容器里比镜像标签里的 commit，本机比 git 远端。


def _mock_settings_path() -> Path:
    return task_queue.data_dir() / "settings.json"


def _mock_setting_state() -> dict[str, Any]:
    path = _mock_settings_path()
    explicit: bool | None = None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "mock" in data:
            explicit = bool(data["mock"])
    except (OSError, ValueError):
        pass
    env_mock = (os.getenv("MODEL_BACKEND") or "").strip().lower() == "mock"
    return {
        "enabled": explicit if explicit is not None else env_mock,
        "source": "setting" if explicit is not None else "env",
        "model_backend_env": os.getenv("MODEL_BACKEND", ""),
    }


@app.get("/api/settings/mock")
def get_mock_setting() -> dict[str, Any]:
    """当前是否全局走 mock（设置页开关优先，其次环境变量 MODEL_BACKEND）。"""
    return _mock_setting_state()


@app.post("/api/settings/mock")
def set_mock_setting(body: dict[str, Any]) -> dict[str, Any]:
    """开启/关闭 mock：写入数据卷 settings.json，全部专家的模型调用统一生效。"""
    if "enabled" not in body:
        raise HTTPException(400, detail={"code": "MOCK_ENABLED_REQUIRED", "message": "缺少 enabled"})
    enabled = bool(body.get("enabled"))
    receipt = write_channel.write_guarded(
        {
            "target": str(_mock_settings_path()),
            "payload": json.dumps({"mock": enabled}, ensure_ascii=False),
            "risk": "low",
            "requester": WEB_OPERATOR,
            "extra": {"action": "settings.mock", "enabled": enabled},
        }
    )
    if receipt.get("status") != "committed":
        raise HTTPException(500, detail={"code": "WRITE_FAILED", "message": "mock 开关写入失败"})
    return _mock_setting_state()


@app.get("/api/system/version")
def system_version() -> dict[str, Any]:
    """当前版本、远端是否有新版本。只查询，不改任何文件；整包缓存 60 秒。"""
    return release.snapshot()


@app.post("/api/system/version/refresh")
def system_version_refresh() -> dict[str, Any]:
    """检查更新：绕过缓存，重新问镜像仓库（或 git 远端）。"""
    return release.snapshot(force=True)


@app.get("/api/system/update/status")
def system_update_status() -> dict[str, Any]:
    """更新进度。重建 web 容器时页面必然断开，回来后就靠这个接口问结果。"""
    return release.update_status()


@app.post("/api/system/update")
def system_update(body: dict[str, Any]) -> dict[str, Any]:
    """确认后更新。

    镜像模式交给容器外的 updater：写个请求就返回，真正的 pull + up 在那边跑，
    结果用 /api/system/update/status 轮询。没有 updater 时退回宿主机命令。
    源码模式做快进合并，有本地改动时拒绝，避免覆盖手工修改。
    """
    try:
        result = release.apply(str(body.get("confirm", "")), by=WEB_OPERATOR)
    except ValueError:
        raise HTTPException(400, detail={"code": "CONFIRM_REQUIRED", "message": "请输入 UPDATE 确认"}) from None
    if result.get("status") == "blocked":
        raise HTTPException(
            409,
            detail={"code": "LOCAL_CHANGES", "message": result["message"], "files": result.get("files", [])},
        )
    if result.get("status") == "error":
        raise HTTPException(502, detail={"code": "UPDATE_FAILED", "message": result["message"]})
    return result


app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
