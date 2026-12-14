"""考核分：自动基线 + 部长覆盖。全部落在 tmp_path，不碰真实排班与审计。"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def assessment(tmp_path, monkeypatch):
    mod = _load("assessment_under_test", "web/assessment.py")
    staffing = tmp_path / "08-staffing" / "investment-system"
    staffing.mkdir(parents=True)
    (staffing / "gm.yaml").write_text(
        "project: investment-system\ndept: gm\nminister: reviewer\nexperts: [redteam]\nstatus: active\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "STAFFING_ROOT", tmp_path / "08-staffing")
    monkeypatch.setattr(mod, "CONFIG_PATH", tmp_path / "assessment.yaml")
    return mod, staffing / "assessment.yaml"


def _seed_data(data_dir, confidence=0.8, reviewed=None):
    """直接造最小数据集：2 步完成、1 步等待，派单时长 1 小时。"""
    db = data_dir / "taskdb.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute(
            """CREATE TABLE flow_runs (run_id TEXT PRIMARY KEY, project TEXT, sop_id TEXT,
               title TEXT, context_json TEXT, status TEXT, current_step INT,
               operator TEXT, created_at TEXT, updated_at TEXT)"""
        )
        conn.execute(
            """CREATE TABLE flow_steps (run_id TEXT, step INT, expert TEXT, question TEXT,
               input_from INT, status TEXT, operator TEXT, finding_json TEXT,
               dispatched_at TEXT, PRIMARY KEY (run_id, step))"""
        )
        conn.execute(
            """CREATE TABLE tasks (id TEXT PRIMARY KEY, project TEXT, title TEXT,
               acceptance_json TEXT, status TEXT, worker TEXT, severity TEXT,
               result_json TEXT, created_at TEXT, updated_at TEXT)"""
        )
        conn.execute(
            """CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT,
               kind TEXT, payload_json TEXT, at TEXT)"""
        )
        conn.execute(
            "INSERT INTO flow_runs VALUES ('r1','investment-system','s','T','{}','in_progress',1,'Owner','2026-01-01T00:00:00+00:00','')"
        )
        for step, expert, status, dispatched in (
            (1, "redteam", "done", "2026-01-01T01:00:00+00:00"),
            (2, "redteam", "done", "2026-01-01T02:00:00+00:00"),
            (3, "senior-dev", "waiting", None),
        ):
            conn.execute(
                "INSERT INTO flow_steps VALUES ('r1',?,?,?,NULL,?,'Owner',NULL,?)",
                (step, expert, f"问题{step}", status, dispatched),
            )
        for i, decision in enumerate(reviewed or []):
            task_id = f"t{i}"
            conn.execute(
                "INSERT INTO tasks VALUES (?, 'investment-system','T','[]','review_pending','redteam','major',NULL,'','')",
                (task_id,),
            )
            conn.execute(
                "INSERT INTO events (task_id,kind,payload_json,at) VALUES (?,'reviewed',?, '')",
                (task_id, json.dumps({"decision": decision})),
            )
    exec_db = data_dir / "execution.sqlite3"
    with sqlite3.connect(exec_db) as conn:
        conn.execute(
            """CREATE TABLE executions (run_id TEXT, status TEXT, expert TEXT,
               result_json TEXT, usage_json TEXT, created_at TEXT)"""
        )
        conn.execute(
            "INSERT INTO executions VALUES ('e1','ok','redteam',?,NULL,'')",
            (json.dumps({"confidence": confidence}),),
        )


def test_baseline_uses_real_signals(assessment, data_dir):
    mod, _ = assessment
    _seed_data(data_dir)
    base = mod.baseline("investment-system", "redteam")
    assert base["evidence"]["completed_steps"] == 2
    assert base["evidence"]["avg_hours"] == 1.5
    assert base["evidence"]["confidence"] == 0.8
    scores = {c["key"]: c["score"] for c in base["components"]}
    assert scores["delivery"] == 20.0           # 2 / 10 * 100
    assert scores["timeliness"] == pytest.approx(96.9, abs=0.1)  # 1 - 1.5/48
    assert scores["quality"] == 80.0
    assert base["score"] is not None


def test_quality_penalty_for_review(assessment, data_dir):
    mod, _ = assessment
    _seed_data(data_dir, reviewed=["revise", "block"])
    base = mod.baseline("investment-system", "redteam")
    # 80 - 10(打回) - 30(否决) = 40
    assert base["evidence"]["revised"] == 1
    assert base["evidence"]["blocked"] == 1
    quality = next(c for c in base["components"] if c["key"] == "quality")
    assert quality["score"] == 40.0


def test_override_requires_minister_reason_and_range(assessment, data_dir):
    mod, _ = assessment
    with pytest.raises(mod.EditError) as e:
        mod.override_score("investment-system", "redteam", 90, "厉害", "stranger")
    assert e.value.code == "NOT_MINISTER"
    with pytest.raises(mod.EditError) as e:
        mod.override_score("investment-system", "redteam", 90, "", "reviewer")
    assert e.value.code == "REASON_REQUIRED"
    with pytest.raises(mod.EditError) as e:
        mod.override_score("investment-system", "redteam", 150, "过高", "reviewer")
    assert e.value.code == "SCORE_OUT_OF_RANGE"


def test_override_final_and_clear(assessment, data_dir):
    mod, path = assessment
    base = mod.score("investment-system", "redteam")
    result = mod.override_score(
        "investment-system", "redteam", 88, "部长复核：顶住催办", "reviewer", requester="web-console"
    )
    assert result["baseline"] == base["baseline"]
    assert result["final"] == 88.0
    assert result["final_source"] == "override"
    assert result["override"]["reason"] == "部长复核：顶住催办"
    assert result["history"][0]["score"] == 88.0
    assert "assessment.override" in (data_dir / "audit.log").read_text(encoding="utf-8")
    assert "redteam" in path.read_text(encoding="utf-8")

    cleared = mod.clear_override("investment-system", "redteam", "reviewer")
    assert cleared["final"] == base["baseline"]
    assert cleared["final_source"] == "baseline"
    assert "assessment.clear" in (data_dir / "audit.log").read_text(encoding="utf-8")


def test_gateway_assessment_routes(assessment, data_dir, monkeypatch):
    mod, _ = assessment
    _seed_data(data_dir)
    gateway = _load("gw_assessment", "web/gateway.py")
    monkeypatch.setattr(gateway, "assessment", mod)
    with TestClient(gateway.app) as client:
        listing = client.get("/api/projects/investment-system/assessment").json()
        assert any(x["expert"] == "redteam" for x in listing)
        detail = client.get("/api/projects/investment-system/assessment/redteam").json()
        assert detail["baseline"] is not None
        bad = client.post(
            "/api/projects/investment-system/assessment/redteam/override",
            json={"score": 90, "reason": "写理由才能覆盖", "by": "outsider"},
        )
        assert bad.status_code == 400
        assert bad.json()["detail"]["code"] == "NOT_MINISTER"
        ok = client.post(
            "/api/projects/investment-system/assessment/redteam/override",
            json={"score": 92, "reason": "部长复核", "by": "reviewer"},
        )
        assert ok.status_code == 200
        assert ok.json()["final"] == 92.0
        staff = client.get("/api/projects/investment-system/staff").json()
        # 部门顺序会随在岗卡增删变化，按人找卡片，别按 staff[0] 的位置取。
        card = next(e for d in staff for e in d["experts"] if e["id"] == "redteam")
        assert card["assessment"]["source"] == "override"
        assert card["assessment"]["final"] == 92.0
