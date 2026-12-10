"""P3：claim 原子性、complete 留痕、peer-review 流转。"""
from __future__ import annotations

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "task_queue_impl", ROOT / "07-assets/services/task-system/queue.py"
)
queue = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(queue)


def test_claim_is_atomic(data_dir):
    queue.init_db()
    queue.create_task("task-1", "investment-system", "查一笔异常", severity="minor")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda worker: queue.claim(worker), ["redteam", "senior-dev"]))
    winners = [r for r in results if r is not None]
    assert len(winners) == 1, results
    assert queue.get_task("task-1")["status"] == "in_progress"


def test_complete_writes_snapshot_and_event(data_dir):
    queue.init_db()
    queue.create_task("task-2", "investment-system", "交付工件", worker="senior-dev")
    queue.claim("senior-dev")
    assert queue.complete("task-2", {"artifact": "doc/result.md", "self_check": "pass"}) is True
    assert (data_dir / "09-tasks" / "task-2.json").exists()
    kinds = [e["kind"] for e in queue.events("task-2")]
    assert "created" in kinds and "claimed" in kinds and "completed" in kinds


def test_complete_requires_artifact_and_in_progress(data_dir):
    queue.init_db()
    queue.create_task("task-3", "investment-system", "缺工件", worker="redteam")
    assert queue.complete("task-3", {}) is False
    queue.claim("redteam")
    assert queue.complete("task-3", {}) is False


def test_major_goes_to_peer_review(data_dir):
    queue.init_db()
    queue.create_task("task-4", "investment-system", "重大结论", severity="major")
    queue.claim("redteam")
    assert queue.complete("task-4", {"artifact": "doc/major.md"}) is True
    assert queue.get_task("task-4")["status"] == "review_pending"
    assert queue.review("task-4", "revise", "证据不足") is True
    assert queue.get_task("task-4")["status"] == "pending"
    assert queue.get_task("task-4")["worker"] is None
