"""模型管理的写通道：读注册表、改默认、开关、改人类可读字段。

正本在 07-assets/registry/models.yaml。凭证永远只从环境变量读，不落盘、不回显。
所有写走 write_guarded(risk="low")：免授权编号，但审计照写。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

WEB_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEB_DIR.parent
GOVERNANCE_DIR = REPO_ROOT / "07-assets" / "services" / "governance"
if str(GOVERNANCE_DIR) not in sys.path:
    sys.path.insert(0, str(GOVERNANCE_DIR))

from write_channel import write_guarded  # noqa: E402

MODELS_PATH = REPO_ROOT / "07-assets" / "registry" / "models.yaml"


class EditError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _load() -> dict[str, Any]:
    return yaml.safe_load(MODELS_PATH.read_text(encoding="utf-8")) or {}


def _write(data: dict[str, Any], requester: str, action: str, model_id: str = "") -> None:
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1 << 20)
    from datetime import datetime, timezone

    receipt = write_guarded({
        "target": str(MODELS_PATH),
        "payload": text,
        "risk": "low",
        "requester": requester,
        "extra": {
            "action": action,
            "subject": model_id,
            "at": datetime.now(timezone.utc).isoformat(),
        },
    })
    if receipt.get("status") != "committed":
        raise EditError("WRITE_FAILED", str(receipt.get("status")))


def public_model(m: dict[str, Any]) -> dict[str, Any]:
    """对外只暴露配置，不暴露任何凭证值（凭证只在环境变量里）。"""
    route = m.get("route") or {}
    return {
        "id": m.get("id"),
        "name": m.get("name") or m.get("id"),
        "backend": m.get("backend"),
        "enabled": bool(m.get("enabled")),
        "description": m.get("description", ""),
        "params": m.get("params") or {},
        "credential_envs": [
            str(route[k]) for k in ("base_url_env", "api_key_env") if route.get(k)
        ],
    }


def list_models() -> dict[str, Any]:
    data = _load()
    return {
        "default": data.get("default"),
        "models": [public_model(m) for m in (data.get("models") or [])],
    }


def _find(data: dict[str, Any], model_id: str) -> dict[str, Any]:
    for m in data.get("models") or []:
        if str(m.get("id")) == model_id:
            return m
    raise EditError("MODEL_NOT_FOUND", model_id)


def set_default(model_id: str, requester: str = "web") -> dict[str, Any]:
    data = _load()
    m = _find(data, model_id)
    if not m.get("enabled"):
        raise EditError("MODEL_DISABLED", "先启用这个模型才能设为默认")
    data["default"] = model_id
    _write(data, requester, "model.default", model_id)
    return list_models()


def toggle(model_id: str, enabled: bool, requester: str = "web") -> dict[str, Any]:
    data = _load()
    m = _find(data, model_id)
    if not enabled and data.get("default") == model_id:
        raise EditError("DEFAULT_CANNOT_DISABLE", "默认模型不能停用，请先换一个默认")
    m["enabled"] = bool(enabled)
    _write(data, requester, "model.toggle", model_id)
    return list_models()


def update(model_id: str, patch: dict[str, Any], requester: str = "web") -> dict[str, Any]:
    """改中文名、说明、能力参数。route 与 backend 不在这里改，避免把系统路由写坏。"""
    data = _load()
    m = _find(data, model_id)
    for key in ("name", "description"):
        if key in patch:
            m[key] = str(patch[key]).strip()
    if "params" in patch and isinstance(patch["params"], dict):
        params = {**m.get("params", {}), **patch["params"]}
        m["params"] = params
    _write(data, requester, "model.update", model_id)
    return list_models()


def resolve(model_id: str | None) -> dict[str, Any]:
    """给调用链用：按 id 取到 backend + 路由配置；未指定则用默认。"""
    data = _load()
    target = model_id or data.get("default")
    if not target:
        raise EditError("NO_DEFAULT_MODEL")
    m = _find(data, str(target))
    if not m.get("enabled"):
        raise EditError("MODEL_DISABLED", str(target))
    route = {**m.get("route", {}), "backend": m.get("backend")}
    return {"id": m.get("id"), "name": m.get("name"), "route": route}
