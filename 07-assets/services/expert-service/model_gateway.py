"""invokeModel 网关入口：解析模型卡，交给对应协议适配器，返回 (finding, usage)。"""
from __future__ import annotations

from typing import Any

from config import REPO_ROOT
from model_config import ModelConfig, resolve_model
from model_providers import get_provider


def _resolve(model_id: str | None) -> dict[str, Any]:
    """兼容旧调用与测试的字典形态；新代码直接用 resolve_model。"""
    return resolve_model(model_id, repo_root=REPO_ROOT).as_dict()


async def invoke_model(
    system: str,
    tools: list[dict[str, Any]],
    question: str,
    context: dict[str, Any],
    budget: dict[str, Any],
    model_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """返回 (finding, usage)。finding 已通过结构校验，usage 记本次 token。"""
    cfg: ModelConfig = resolve_model(model_id, repo_root=REPO_ROOT)
    provider = get_provider(cfg.backend)
    return await provider.complete(cfg, system, tools, question, context, budget)
