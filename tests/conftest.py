"""测试公共设置：把各服务目录加入 sys.path，凭证走环境变量。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for relative in (
    "07-assets/services/expert-service",
    "07-assets/services/task-system",
    "07-assets/services/governance",
    "07-assets/services/project-service",
    "07-assets/tools/asset-add",
    "07-assets/tools/project-bootstrap",
    "07-assets/tools",
):
    path = str(ROOT / relative)
    if path not in sys.path:
        # append 而不是 insert：避免本地 queue.py 盖住标准库 queue。
        sys.path.append(path)

os.environ["INVESTMENT_SYSTEM_API_KEY"] = "test-investment-key"
os.environ["INTERNAL_WEB_API_KEY"] = "test-web-key"
os.environ["MODEL_BACKEND"] = "mock"


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    target = tmp_path / "data"
    target.mkdir()
    monkeypatch.setenv("AIEMPLOYEE_DATA_DIR", str(target))
    return target
