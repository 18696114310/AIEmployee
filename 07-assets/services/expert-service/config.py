"""路径与配置读取。定义住仓库，状态住仓外，凭证只读环境变量。"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

SERVICE_DIR = Path(__file__).resolve().parent
SERVICES_DIR = SERVICE_DIR.parent
ASSETS_DIR = SERVICES_DIR.parent
REPO_ROOT = ASSETS_DIR.parent

EXPERTS_DIR = REPO_ROOT / "06-experts"
REGISTRY_PATH = ASSETS_DIR / "registry" / "registry.yaml"
PROVISION_PATH = REPO_ROOT / "provision.yaml"
INTERFACES_PATH = REPO_ROOT / "interfaces.yaml"


def data_dir() -> Path:
    """任务库、execution 记录、审计日志、结案快照的统一落点，默认在仓库外。"""
    raw = os.getenv("AIEMPLOYEE_DATA_DIR")
    if raw:
        return Path(raw).expanduser().resolve()
    return (REPO_ROOT.parent / "aiemployee-data").resolve()


def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_registry() -> dict:
    return load_yaml(REGISTRY_PATH)


def load_provision() -> dict:
    return load_yaml(PROVISION_PATH)


def load_interfaces() -> dict:
    return load_yaml(INTERFACES_PATH)


def concurrency_limit() -> int:
    """本地模型按显存、云端按 rate limit 自己配，文档不写死数值。"""
    try:
        return max(1, int(os.getenv("EXPERT_CONCURRENCY", "4")))
    except ValueError:
        return 4
