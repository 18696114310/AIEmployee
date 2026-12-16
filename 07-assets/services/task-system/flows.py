"""人工编排流程台：SOP 是给人看的菜单，人决定派给谁、何时推进。

数据落在仓外 taskdb.sqlite3，两张表：flow_runs（一次流程）、flow_steps（每个步骤）。
状态机刻意简单，因为人就是状态机：
  run:  in_progress -> done
  step: waiting -> ready -> done
只有"推进"动作会把下一步从 waiting 变成 ready，系统不自动往下跑。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVICE_DIR = Path(__file__).resolve().parent
GOVERNANCE_DIR = SERVICE_DIR.parent / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))
from write_channel import write_guarded  # noqa: E402

REPO_ROOT = SERVICE_DIR.parents[2]
SOP_DIR = REPO_ROOT / "07-assets" / "sop"
REGISTRY_PATH = REPO_ROOT / "07-assets" / "registry" / "registry.yaml"
EXPERTS_DIR = REPO_ROOT / "06-experts"


def data_dir() -> Path:
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (REPO_ROOT.parent / "aiemployee-data").resolve()


def db_path() -> Path:
    return data_dir() / "taskdb.sqlite3"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS flow_runs (
                run_id TEXT PRIMARY KEY,
                project TEXT NOT NULL,
                sop_id TEXT NOT NULL,
                title TEXT NOT NULL,
                context_json TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step INT NOT NULL,
                operator TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS flow_steps (
                run_id TEXT NOT NULL,
                step INT NOT NULL,
                expert TEXT NOT NULL,
                question TEXT NOT NULL,
                input_from INT,
                status TEXT NOT NULL,
                operator TEXT,
                finding_json TEXT,
                dispatched_at TEXT,
                definition_hash TEXT,
                PRIMARY KEY (run_id, step)
            )
            """
        )
        step_cols = {row[1] for row in conn.execute("PRAGMA table_info(flow_steps)")}
        if "definition_hash" not in step_cols:
            conn.execute("ALTER TABLE flow_steps ADD COLUMN definition_hash TEXT")
        if "attempt" not in step_cols:
            # 旧库已有步骤视为用过第 1 次尝试，后续重试从第 2 次编号开始，避免撞上旧账本。
            conn.execute("ALTER TABLE flow_steps ADD COLUMN attempt INTEGER NOT NULL DEFAULT 0")
            conn.execute("UPDATE flow_steps SET attempt=1")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS flow_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step INT,
                action TEXT NOT NULL,
                operator TEXT NOT NULL,
                at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_flow_events_run ON flow_events(run_id)"
        )
        _backfill_dispatch(conn)


def _emit(
    conn: sqlite3.Connection,
    run_id: str,
    step: int | None,
    action: str,
    operator: str,
    at: str = "",
) -> None:
    """记一次人工操作。调度/裁决的统计全靠这张表，原来只写审计不落库。"""
    conn.execute(
        "INSERT INTO flow_events (run_id, step, action, operator, at) VALUES (?, ?, ?, ?, ?)",
        (run_id, step, action, operator, at or _now()),
    )


def _backfill_dispatch(conn: sqlite3.Connection) -> None:
    """老库没有事件表：把已有派单记录补成 dispatch 事件，不让部长指标从零开始。

    flow_steps.operator 只在 record_dispatch 里写，语义就是派单人，所以这条回填是准的。
    advance/close 过去没有落库，无法回填，只能从此刻开始记。
    """
    exists = conn.execute("SELECT COUNT(*) FROM flow_events").fetchone()
    if int(exists[0] or 0) > 0:
        return
    conn.execute(
        """INSERT INTO flow_events (run_id, step, action, operator, at)
           SELECT run_id, step, 'dispatch', operator, dispatched_at
             FROM flow_steps
            WHERE operator IS NOT NULL AND operator <> '' AND dispatched_at IS NOT NULL"""
    )


def _yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError:
        return {}
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def list_sops() -> list[dict[str, Any]]:
    """SOP 菜单：从注册表取 kind=sop 的条目，正文解析成步骤表。"""
    registry = _yaml(REGISTRY_PATH)
    out: list[dict[str, Any]] = []
    for asset in registry.get("assets", []):
        if asset.get("kind") != "sop":
            continue
        sop_id = str(asset.get("id", ""))
        sop = parse_sop(sop_id)
        if sop is None:
            continue
        out.append(
            {
                "id": sop_id,
                "name": sop["name"],
                "steps": sop["steps"],
                "used_by": list(asset.get("used_by") or []),
            }
        )
    return out


def parse_sop(sop_id: str) -> dict[str, Any] | None:
    """解析 SOP.md 里的 markdown 步骤表：step / expert / question / input_from。"""
    candidates = [SOP_DIR / sop_id / "SOP.md", SOP_DIR / sop_id.split("@")[0] / "SOP.md"]
    path = next((p for p in candidates if p.exists()), None)
    if path is None:
        return None
    raw = path.read_text(encoding="utf-8")
    title = sop_id.split("@")[0]
    for line in raw.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    steps: list[dict[str, Any]] = []
    for line in raw.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        if not cells[0].isdigit():
            continue
        upstream = None if cells[3] in ("-", "", "—") else int(cells[3])
        steps.append(
            {
                "step": int(cells[0]),
                "expert": cells[1],
                "question": "" if cells[2] in ("-", "", "—") else cells[2],
                "input_from": upstream,
            }
        )
    steps.sort(key=lambda s: s["step"])
    if not steps:
        return None
    return {"id": sop_id, "name": title, "steps": steps}


def render_question(template: str, context: dict[str, Any]) -> str:
    """把问题模板里的 {key} 用 context 填值，缺值留空串。"""
    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        value = context.get(key, "")
        return str(value)
    return re.sub(r"\{([a-zA-Z0-9_]+)\}", fill, template)


def _read_contract(expert_id: str) -> tuple[dict[str, Any], dict[str, str]]:
    """读专家卡：frontmatter 与 职责/输入/输出/边界 四段。口径只认专家卡这一处。"""
    card = EXPERTS_DIR / expert_id / "expert.md"
    if not card.exists():
        return {}, {}
    raw = card.read_text(encoding="utf-8")
    front: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            try:
                import yaml

                front = yaml.safe_load(parts[1]) or {}
            except Exception:  # noqa: BLE001
                front = {}
            body = parts[2]
    sections: dict[str, str] = {}
    current = ""
    buf: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            if current:
                sections[current] = "\n".join(buf).strip()
            current = line[3:].strip()
            buf = []
        elif current:
            buf.append(line)
    if current:
        sections[current] = "\n".join(buf).strip()
    return front, sections


def _auto_question(expert_id: str, context: dict[str, Any]) -> str:
    """SOP 步骤问题为 - 时，按专家卡口径现场组装问题，不在 SOP 里复制文案。"""
    front, sections = _read_contract(expert_id)
    name = str(front.get("name") or expert_id)
    parts = [f"你是{name}。请按以下口径完成本步骤，并通过 submit_finding 提交结论单："]
    for title in ("职责", "输入", "输出", "边界"):
        value = (sections.get(title) or "").strip()
        if value:
            parts.append(f"{title}：{value}")
    try:
        snapshot = json.dumps(context, ensure_ascii=False)
    except (TypeError, ValueError):
        snapshot = str(context)
    if len(snapshot) > 2000:
        snapshot = snapshot[:2000] + "…"
    parts.append(f"本次任务上下文：{snapshot}")
    return "\n".join(parts)


def _definition_hash(expert_id: str, project: str) -> str:
    """本次派单所引用的口径指纹：专家卡 + 人格 + 该项目下该专家的岗位卡。"""
    digest = hashlib.sha256()
    for path in (
        EXPERTS_DIR / expert_id / "expert.md",
        EXPERTS_DIR / expert_id / "persona.md",
    ):
        if path.exists():
            digest.update(path.read_bytes())
    pos_dir = REPO_ROOT / "07-assets" / "positions"
    if pos_dir.exists():
        try:
            import yaml
        except ImportError:
            yaml = None
        for card in sorted(pos_dir.glob("*.yaml")):
            try:
                spec = yaml.safe_load(card.read_text(encoding="utf-8")) or {} if yaml else {}
            except Exception:  # noqa: BLE001
                continue
            if str(spec.get("expert") or "") == expert_id and str(spec.get("project") or "") == project:
                digest.update(card.read_bytes())
    return digest.hexdigest()[:16]


def create_flow(
    run_id: str,
    project: str,
    sop_id: str,
    context: dict[str, Any],
    operator: str,
    title: str = "",
) -> dict[str, Any]:
    """建一条流程：第 1 步 ready，其余 waiting。不自动派单。"""
    init_db()
    sop = parse_sop(sop_id)
    if sop is None:
        return {"status": "FAIL", "code": "SOP_NOT_FOUND", "message": sop_id}
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", run_id):
        return {
            "status": "FAIL",
            "code": "RUN_ID_MISMATCH",
            "message": "流程编号只能包含英文、数字、短横线和下划线，且不能使用中文；中文标题请填在「流程名称」里",
        }
    display_title = str(title or "").strip() or sop["name"]
    now = _now()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute("SELECT 1 FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if exists:
            conn.commit()
            return {
                "status": "FAIL",
                "code": "RUN_ID_CONFLICT",
                "message": "这个流程编号已经被使用，请换一个编号或留空自动生成",
            }
        conn.execute(
            """INSERT INTO flow_runs
               (run_id, project, sop_id, title, context_json, status, current_step, operator, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                project,
                sop_id,
                display_title,
                json.dumps(context, ensure_ascii=False),
                "in_progress",
                sop["steps"][0]["step"],
                operator,
                now,
                now,
            ),
        )
        for s in sop["steps"]:
            conn.execute(
                """INSERT INTO flow_steps
                   (run_id, step, expert, question, input_from, status, operator, finding_json, dispatched_at)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL)""",
                (
                    run_id,
                    s["step"],
                    s["expert"],
                    render_question(s["question"], context),
                    s["input_from"],
                    "ready" if s["step"] == sop["steps"][0]["step"] else "waiting",
                ),
            )
        _emit(conn, run_id, sop["steps"][0]["step"], "create", operator, now)
        conn.commit()
    return get_flow(run_id) or {"status": "FAIL", "code": "NOT_FOUND"}


def get_flow(run_id: str) -> dict[str, Any] | None:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        run = conn.execute("SELECT * FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            return None
        rows = conn.execute(
            "SELECT * FROM flow_steps WHERE run_id=? ORDER BY step", (run_id,)
        ).fetchall()
    data = dict(run)
    data["context"] = json.loads(data.pop("context_json"))
    steps: list[dict[str, Any]] = []
    for row in rows:
        step = dict(row)
        if step.get("finding_json"):
            step["finding"] = json.loads(step.pop("finding_json"))
        else:
            step.pop("finding_json")
        steps.append(step)
    data["steps"] = steps
    return data


def list_flows(project: str) -> list[dict[str, Any]]:
    init_db()
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM flow_runs WHERE project=? ORDER BY created_at DESC", (project,)
        ).fetchall()
    out = []
    for row in rows:
        data = dict(row)
        data["context"] = json.loads(data.pop("context_json"))
        counts = conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS finished,
                      SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS skipped
                 FROM flow_steps WHERE run_id=?""",
            (row["run_id"],),
        ).fetchone()
        data["total_steps"] = int(counts["total"] or 0)
        data["done_steps"] = int(counts["finished"] or 0)
        data["skipped_steps"] = int(counts["skipped"] or 0)
        out.append(data)
    return out


def _expert_model(expert_id: str) -> str:
    """专家卡 frontmatter 的 model；none 表示这人只占位、不接派单。"""
    import yaml

    card = EXPERTS_DIR / expert_id / "expert.md"
    if not card.exists():
        return ""
    raw = card.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        return ""
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return ""
    front = yaml.safe_load(parts[1]) or {}
    return str(front.get("model") or "").strip()


def pending_dispatch(run_id: str, step: int, expert: str) -> tuple[dict[str, Any] | None, str]:
    """派单前置校验：步骤必须 ready，返回给网关要调模型的完整请求。

    返回 (payload, "") 表示可派；(None, code) 表示拒绝。
    """
    flow = get_flow(run_id)
    if flow is None:
        return None, "RUN_ID_UNKNOWN"
    if flow["status"] != "in_progress":
        return None, "FLOW_CLOSED"
    target = next((s for s in flow["steps"] if s["step"] == step), None)
    if target is None:
        return None, "STEP_UNKNOWN"
    if target["status"] != "ready":
        return None, "ALREADY_DISPATCHED" if target["status"] == "done" else "STEP_NOT_READY"
    chosen = expert or target["expert"]
    # 不接派单的人：前端下拉已隐藏，这里挡住手改请求或老页面的漏网之鱼。
    if _expert_model(chosen) == "none":
        return None, "EXPERT_NO_MODEL"
    upstream = None
    if target.get("input_from"):
        prev = next((s for s in flow["steps"] if s["step"] == target["input_from"]), None)
        upstream = prev.get("finding") if prev else None
    context = {**flow["context"], "upstream": upstream}
    project = str(flow.get("project") or "")
    base_question = str(target.get("question") or "").strip()
    question = base_question or _auto_question(chosen, context)
    payload = {
        "run_id": f"{run_id}-s{step}",
        "expert": chosen,
        "question": question,
        "context": context,
        "project": project,
        "definition_hash": _definition_hash(chosen, project),
    }
    return payload, ""


def step_run_id(run_id: str, step: int, attempt: int) -> str:
    """每步每次尝试的专家请求编号；首次沿用旧格式，重试追加尝试序号避开账本缓存。"""
    if attempt <= 1:
        return f"{run_id}-s{step}"
    return f"{run_id}-s{step}-a{attempt}"


def begin_attempt(run_id: str, step: int) -> int:
    """给重试或重复派单分配新的尝试序号；步骤不是待派状态时返回 0。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None or run[0] != "in_progress":
            conn.commit()
            return 0
        row = conn.execute(
            "SELECT status, COALESCE(attempt, 0) FROM flow_steps WHERE run_id=? AND step=?",
            (run_id, step),
        ).fetchone()
        if row is None or row[0] != "ready":
            conn.commit()
            return 0
        attempt = int(row[1] or 0) + 1
        conn.execute(
            "UPDATE flow_steps SET attempt=? WHERE run_id=? AND step=?", (attempt, run_id, step)
        )
        conn.commit()
        return attempt


def rollback(run_id: str, step: int, operator: str, action: str = "rollback") -> dict[str, Any]:
    """回退到某一步：清空本步与后续结论，本步退回待派，流程自动重新打开。"""
    init_db()
    kind = action if action in ("rollback", "retry") else "rollback"
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            conn.commit()
            return {"status": "FAIL", "code": "RUN_ID_UNKNOWN"}
        target = conn.execute(
            "SELECT status FROM flow_steps WHERE run_id=? AND step=?", (run_id, step)
        ).fetchone()
        if target is None:
            conn.commit()
            return {"status": "FAIL", "code": "STEP_UNKNOWN"}
        if target[0] not in ("done", "skipped"):
            conn.commit()
            return {"status": "FAIL", "code": "STEP_NOT_DONE"}
        now = _now()
        conn.execute(
            """UPDATE flow_steps
               SET status='ready', operator=NULL, finding_json=NULL,
                   dispatched_at=NULL, definition_hash=NULL
               WHERE run_id=? AND step=?""",
            (run_id, step),
        )
        conn.execute(
            """UPDATE flow_steps
               SET status='waiting', operator=NULL, finding_json=NULL,
                   dispatched_at=NULL, definition_hash=NULL
               WHERE run_id=? AND step>?""",
            (run_id, step),
        )
        conn.execute(
            "UPDATE flow_runs SET status='in_progress', current_step=?, updated_at=? WHERE run_id=?",
            (step, now, run_id),
        )
        _emit(conn, run_id, step, kind, operator, now)
        conn.commit()
    return get_flow(run_id) or {"status": "FAIL", "code": "NOT_FOUND"}


def skip_step(run_id: str, step: int, operator: str) -> dict[str, Any]:
    """跳过当前待派步骤（不调用模型），直接解锁下一步；最后一步跳过则结案。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            conn.commit()
            return {"status": "FAIL", "code": "RUN_ID_UNKNOWN"}
        if run[0] != "in_progress":
            conn.commit()
            return {"status": "FAIL", "code": "FLOW_CLOSED"}
        target = conn.execute(
            "SELECT status FROM flow_steps WHERE run_id=? AND step=?", (run_id, step)
        ).fetchone()
        if target is None:
            conn.commit()
            return {"status": "FAIL", "code": "STEP_UNKNOWN"}
        if target[0] != "ready":
            conn.commit()
            return {
                "status": "FAIL",
                "code": "ALREADY_DISPATCHED" if target[0] == "done" else "STEP_NOT_READY",
            }
        now = _now()
        conn.execute(
            """UPDATE flow_steps
               SET status='skipped', operator=?, finding_json=NULL,
                   dispatched_at=?, definition_hash=NULL
               WHERE run_id=? AND step=?""",
            (operator, now, run_id, step),
        )
        nxt = conn.execute(
            "SELECT step FROM flow_steps WHERE run_id=? AND step>? ORDER BY step LIMIT 1",
            (run_id, step),
        ).fetchone()
        if nxt is None:
            conn.execute(
                "UPDATE flow_runs SET status='done', updated_at=? WHERE run_id=?", (now, run_id)
            )
        else:
            conn.execute(
                "UPDATE flow_steps SET status='ready' WHERE run_id=? AND step=?",
                (run_id, nxt[0]),
            )
            conn.execute(
                "UPDATE flow_runs SET current_step=?, updated_at=? WHERE run_id=?",
                (nxt[0], now, run_id),
            )
        _emit(conn, run_id, step, "skip", operator, now)
        conn.commit()
    return get_flow(run_id) or {"status": "FAIL", "code": "NOT_FOUND"}


def reopen(run_id: str, operator: str) -> dict[str, Any]:
    """重新打开已结案流程，保留已有步骤结果，继续从当前步骤操作。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            conn.commit()
            return {"status": "FAIL", "code": "RUN_ID_UNKNOWN"}
        if run[0] != "done":
            conn.commit()
            return {"status": "FAIL", "code": "FLOW_NOT_CLOSED"}
        now = _now()
        conn.execute(
            "UPDATE flow_runs SET status='in_progress', updated_at=? WHERE run_id=?",
            (now, run_id),
        )
        _emit(conn, run_id, None, "reopen", operator, now)
        conn.commit()
    return get_flow(run_id) or {"status": "FAIL", "code": "NOT_FOUND"}


def record_dispatch(
    run_id: str,
    step: int,
    expert: str,
    finding: dict[str, Any],
    operator: str,
    definition_hash: str = "",
) -> bool:
    """把结论写回步骤，状态 done。事务内校验，防重复派单。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status FROM flow_steps WHERE run_id=? AND step=?", (run_id, step)
        ).fetchone()
        if row is None or row[0] != "ready":
            conn.commit()
            return False
        conn.execute(
            """UPDATE flow_steps
               SET status='done', expert=?, operator=?, finding_json=?, dispatched_at=?,
                   definition_hash=?
               WHERE run_id=? AND step=?""",
            (
                expert,
                operator,
                json.dumps(finding, ensure_ascii=False),
                _now(),
                definition_hash,
                run_id,
                step,
            ),
        )
        _emit(conn, run_id, step, "dispatch", operator)
        conn.commit()
    return True


def advance(run_id: str, step: int, operator: str) -> dict[str, Any]:
    """人确认结论后推进：下一步 waiting -> ready，最后一步则结案。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            conn.commit()
            return {"status": "FAIL", "code": "RUN_ID_UNKNOWN"}
        if run[0] != "in_progress":
            conn.commit()
            return {"status": "FAIL", "code": "FLOW_CLOSED"}
        current = conn.execute(
            "SELECT status FROM flow_steps WHERE run_id=? AND step=?", (run_id, step)
        ).fetchone()
        if current is None or current[0] != "done":
            conn.commit()
            return {"status": "FAIL", "code": "STEP_NOT_DONE"}
        nxt = conn.execute(
            "SELECT step FROM flow_steps WHERE run_id=? AND step>? ORDER BY step LIMIT 1",
            (run_id, step),
        ).fetchone()
        now = _now()
        if nxt is None:
            conn.execute(
                "UPDATE flow_runs SET status='done', updated_at=? WHERE run_id=?", (now, run_id)
            )
            _emit(conn, run_id, step, "advance", operator, now)
            conn.commit()
            return {"status": "done", "run_id": run_id}
        conn.execute(
            "UPDATE flow_steps SET status='ready' WHERE run_id=? AND step=?",
            (run_id, nxt[0]),
        )
        conn.execute(
            "UPDATE flow_runs SET current_step=?, updated_at=? WHERE run_id=?",
            (nxt[0], now, run_id),
        )
        _emit(conn, run_id, step, "advance", operator, now)
        conn.commit()
    return {"status": "advanced", "run_id": run_id, "current_step": nxt[0]}


def close_flow(run_id: str, operator: str) -> dict[str, Any]:
    """人主动结案（提前终止），写审计。"""
    init_db()
    with sqlite3.connect(db_path(), timeout=10) as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute("SELECT status FROM flow_runs WHERE run_id=?", (run_id,)).fetchone()
        if run is None:
            conn.commit()
            return {"status": "FAIL", "code": "RUN_ID_UNKNOWN"}
        if run[0] != "in_progress":
            conn.commit()
            return {"status": "FAIL", "code": "FLOW_CLOSED"}
        conn.execute(
            "UPDATE flow_runs SET status='done', updated_at=? WHERE run_id=?", (_now(), run_id)
        )
        _emit(conn, run_id, None, "close", operator)
        conn.commit()
    write_guarded(
        {
            "target": str(data_dir() / "flow-runs" / f"{run_id}.json"),
            "payload": json.dumps({"run_id": run_id, "operator": operator}, ensure_ascii=False),
            "risk": "low",
            "requester": "flow-console",
        }
    )
    return {"status": "done", "run_id": run_id}


def done_by_expert(project: str) -> dict[str, int]:
    """按专家统计本项目已完成的流程步数。部长的「裁决」用这个口径，不是人工操作数。"""
    init_db()
    with sqlite3.connect(db_path()) as conn:
        rows = conn.execute(
            """SELECT s.expert, COUNT(*)
                 FROM flow_steps s
                 JOIN flow_runs r ON r.run_id = s.run_id
                WHERE r.project = ? AND s.status = 'done'
                GROUP BY s.expert""",
            (project,),
        ).fetchall()
    return {str(key): int(value) for key, value in rows if key}


def operator_stats(project: str) -> dict[str, dict[str, int]]:
    """按操作人聚合流程动作：dispatch 记调度，advance/close 记裁决。"""
    init_db()
    with sqlite3.connect(db_path()) as conn:
        rows = conn.execute(
            """SELECT e.operator, e.action, COUNT(*)
                 FROM flow_events e
                 JOIN flow_runs r ON r.run_id = e.run_id
                WHERE r.project = ?
                GROUP BY e.operator, e.action""",
            (project,),
        ).fetchall()
    out: dict[str, dict[str, int]] = {}
    for operator, action, count in rows:
        slot = out.setdefault(operator, {"dispatched": 0, "judged": 0})
        if action == "dispatch":
            slot["dispatched"] += int(count)
        elif action in ("advance", "close", "rollback", "retry", "skip", "reopen"):
            slot["judged"] += int(count)
    return out


def flow_events(run_id: str) -> list[dict[str, Any]]:
    """流程留痕：以 flow_events 表为准，人做过的每个动作都要看得见。

    原来只从 flow_steps 拼派单记录，advance/close 明明记了库却在界面上消失，
    点了结案看不到任何反馈，让人以为流程没结束。
    """
    init_db()
    flow = get_flow(run_id)
    if flow is None:
        return []
    labels = {
        "create": "建流程",
        "dispatch": "派单",
        "advance": "推进",
        "close": "结案",
        "rollback": "回退",
        "retry": "重试",
        "skip": "跳过",
        "reopen": "重新打开",
    }
    with sqlite3.connect(db_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT step, action, operator, at FROM flow_events WHERE run_id=? ORDER BY id",
            (run_id,),
        ).fetchall()
    expert_by_step = {s["step"]: s.get("expert", "") for s in flow["steps"]}
    out: list[dict[str, Any]] = []
    has_create = False
    for row in rows:
        action = str(row["action"] or "")
        if action == "create":
            has_create = True
        ev: dict[str, Any] = {
            "kind": action,
            "label": labels.get(action, action),
            "step": int(row["step"] or 0),
            "operator": str(row["operator"] or ""),
            "at": str(row["at"] or ""),
        }
        if action == "dispatch":
            ev["expert"] = expert_by_step.get(ev["step"], "")
        out.append(ev)
    # 老库建流程时还没有事件表，补一条，免得留痕缺开头。
    if not has_create:
        out.insert(
            0,
            {
                "kind": "create",
                "label": labels["create"],
                "step": 0,
                "operator": flow["operator"],
                "at": flow["created_at"],
            },
        )
    return out
