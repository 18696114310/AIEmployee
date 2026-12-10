"""invokeModel 网关。本地与云端模型走同一个接口，先给离线 Mock，真实后端后接。"""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

from tools import SUBMIT_FINDING_SCHEMA, execute_tool

TOOL_NAME = "submit_finding"


async def invoke_model(
    system: str,
    tools: list[dict[str, Any]],
    question: str,
    context: dict[str, Any],
    budget: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    """返回 (finding, usage)。finding 已通过结构校验，usage 记本次 token。"""
    backend = os.getenv("MODEL_BACKEND", "mock").lower()
    if backend == "mock":
        return _mock(question, context, system)
    if backend in ("openai-compatible", "local", "cloud"):
        return await _openai_compatible(system, tools, question, context, budget)
    raise ValueError(f"unknown MODEL_BACKEND: {backend}")


def _mock(
    question: str, context: dict[str, Any], system: str
) -> tuple[dict[str, Any], dict[str, int]]:
    """离线可跑：按问题给一条确定结论，便于验证整条链路。"""
    evidence = [f"context.{k} 已提供" for k in sorted(context)] or [
        "未提供调用方状态快照，无法核对具体数据点"
    ]
    finding = {
        "conclusion": f"针对「{question}」，当前证据不足以定性，建议先补齐基线再判断。",
        "evidence": evidence,
        "confidence": 0.72,
        "proposed_change": {"action": "补充基线与目标后再评估", "executed": False},
    }
    usage = {
        "input_tokens": len(system) // 4 + len(question) // 4,
        "output_tokens": 120,
    }
    return finding, usage


async def _openai_compatible(
    system: str,
    tools: list[dict[str, Any]],
    question: str,
    context: dict[str, Any],
    budget: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    base_url = os.getenv("MODEL_BASE_URL", "").rstrip("/")
    api_key = os.getenv("MODEL_API_KEY", "")
    model = os.getenv("MODEL_NAME", "local-model")
    if not base_url:
        raise ValueError("MODEL_BASE_URL 未配置")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": f"问题：{question}\n状态快照：{json.dumps(context, ensure_ascii=False)}",
        },
    ]
    tools = tools or [SUBMIT_FINDING_SCHEMA]
    timeout = float(budget.get("timeout_s", 60))
    usage = {"input_tokens": 0, "output_tokens": 0}
    total = 0

    async with httpx.AsyncClient(timeout=timeout) as client:
        # 同一 run_id 的多轮对话串行；只读工具回填后再请求模型，直到 submit_finding。
        for _ in range(6):
            payload = {
                "model": model,
                "messages": messages,
                "tools": tools,
                "tool_choice": {"type": "function", "function": {"name": TOOL_NAME}},
            }
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
            raw = body.get("usage") or {}
            total += 1
            usage = {
                "input_tokens": usage["input_tokens"] + raw.get("prompt_tokens", 0),
                "output_tokens": usage["output_tokens"] + raw.get("completion_tokens", 0),
            }
            message = body["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            target = next(
                (c for c in calls if c.get("function", {}).get("name") == TOOL_NAME), None
            )
            if target is not None:
                return json.loads(target["function"]["arguments"]), usage
            messages.append({"role": "assistant", "content": message.get("content") or ""})
            for call in calls:
                name = call.get("function", {}).get("name", "")
                args = json.loads(call.get("function", {}).get("arguments") or "{}")
                result = execute_tool(name, args, context)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
    raise ValueError("六轮内模型未调用 submit_finding")
