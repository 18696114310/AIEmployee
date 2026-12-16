"""模型配置解析：模型卡、环境变量与模拟开关收敛成一个 ModelConfig。

这里只读配置，不发网络请求；凭证只从环境变量读，ModelConfig 的 repr 不显示密钥。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from config import REPO_ROOT, data_dir


@dataclass(frozen=True)
class ModelConfig:
    card_id: str
    name: str
    backend: str
    model: str
    base_url: str = ""
    api_key: str = field(default="", repr=False)
    base_url_env: str = ""
    api_key_env: str = ""

    def as_dict(self) -> dict[str, Any]:
        """兼容旧 _resolve 的字典形态，仅在进程内使用。"""
        return {
            "backend": self.backend,
            "model": self.model,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "name": self.name,
            "card_id": self.card_id,
            "base_url_env": self.base_url_env,
            "api_key_env": self.api_key_env,
        }


def runtime_mock() -> bool | None:
    """数据卷 settings.json 里的 mock 开关；没有或读不到时返回 None。"""
    try:
        path = data_dir() / "settings.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "mock" in data:
            return bool(data["mock"])
    except (OSError, ValueError, TypeError):
        pass
    return None


def _read_models(repo_root: Path) -> dict[str, Any]:
    path = repo_root / "07-assets" / "registry" / "models.yaml"
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}


def resolve_model(
    model_id: str | None = None, repo_root: Path | str | None = None
) -> ModelConfig:
    """按模型卡解析路由。

    优先级保持原状：settings.json 的 mock 开关最先；显式关闭时按卡片 backend 走；
    没有开关记录时 MODEL_BACKEND 环境变量优先于卡片 backend。
    接口地址优先读卡片声明的环境变量，为空再用卡片里的 route.base_url。
    密钥只读卡片声明的环境变量，不会回退到其他模型的通用密钥。
    """
    root = Path(repo_root) if repo_root is not None else REPO_ROOT
    override = runtime_mock()
    if override is True:
        return ModelConfig(
            card_id=str(model_id or ""),
            name="模拟模型",
            backend="mock",
            model="mock",
        )

    data = _read_models(root)
    models = {str(m.get("id")): m for m in (data.get("models") or []) if isinstance(m, dict)}
    target = model_id or data.get("default")
    card = models.get(str(target)) if target else None

    if card is None:
        backend = os.getenv("MODEL_BACKEND", "mock").lower()
        if override is False and backend == "mock":
            backend = "openai-compatible"
        return ModelConfig(
            card_id=str(target or ""),
            name=str(target or backend),
            backend=backend,
            model=os.getenv("MODEL_NAME", "local-model"),
            base_url=os.getenv("MODEL_BASE_URL", "").strip().rstrip("/"),
            api_key=os.getenv("MODEL_API_KEY", "").strip(),
            base_url_env="MODEL_BASE_URL",
            api_key_env="MODEL_API_KEY",
        )

    route = card.get("route") or {}
    if override is False:
        backend = str(card.get("backend") or "openai-compatible").lower()
    else:
        backend = str(os.getenv("MODEL_BACKEND") or card.get("backend") or "mock").lower()

    base_url_env = str(route.get("base_url_env") or "").strip()
    if base_url_env:
        base_url = os.getenv(base_url_env, "").strip()
    else:
        base_url = os.getenv("MODEL_BASE_URL", "").strip()
        if base_url:
            base_url_env = "MODEL_BASE_URL"
    if not base_url:
        base_url = str(route.get("base_url") or "").strip()

    api_key_env = str(route.get("api_key_env") or "").strip()
    if api_key_env:
        api_key = os.getenv(api_key_env, "").strip()
    else:
        api_key_env = "MODEL_API_KEY"
        api_key = os.getenv(api_key_env, "").strip()

    model = str(route.get("model") or os.getenv("MODEL_NAME", "local-model"))
    return ModelConfig(
        card_id=str(card.get("id") or target or ""),
        name=str(card.get("name") or target),
        backend=backend,
        model=model,
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        base_url_env=base_url_env,
        api_key_env=api_key_env,
    )
