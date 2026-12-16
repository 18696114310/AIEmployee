"""submit_finding 的函数定义与校验。用 function calling 强制结构，比让模型自己拼 JSON 可靠。"""
from __future__ import annotations

from typing import Any

READ_CONTEXT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "read_context",
        "description": "只读：取调用方状态快照里指定 key 的值。",
        "parameters": {
            "type": "object",
            "properties": {"key": {"type": "string"}},
            "required": ["key"],
        },
    },
}


SUBMIT_FINDING_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit_finding",
        "description": "提交本次调研的结构化结论，调用后本次调研结束。",
        "parameters": {
            "type": "object",
            "properties": {
                "conclusion": {
                    "type": "string",
                    "description": "一句话结论：先给明确判定（通过 / 不通过 / 需人工复核 / 依据不足），再用不超过两句说明核心理由",
                },
                "evidence": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "核查要点 2 至 4 条：写清已核对的具体事实或缺失的依据，不要只列字段名",
                },
                "confidence": {
                    "type": "number",
                    "description": "0 到 1 之间，表示现有依据的充分度，不是通过概率",
                },
                "proposed_change": {
                    "type": "object",
                    "description": "建议动作：写清下一步谁做什么；只建议不执行，executed 必须为 false",
                },
            },
            "required": ["conclusion", "evidence", "confidence", "proposed_change"],
        },
    },
}


def validate_finding(payload: dict[str, Any]) -> str | None:
    """返回错误码；None 表示校验通过。"""
    required = ("conclusion", "evidence", "confidence", "proposed_change")
    if any(k not in payload for k in required):
        return "FINDING_INCOMPLETE"
    if not isinstance(payload["conclusion"], str) or not payload["conclusion"].strip():
        return "FINDING_INCOMPLETE"
    if not isinstance(payload["evidence"], list) or not all(
        isinstance(x, str) for x in payload["evidence"]
    ):
        return "FINDING_INCOMPLETE"
    if not isinstance(payload["proposed_change"], dict):
        return "FINDING_INCOMPLETE"
    confidence = payload["confidence"]
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        return "FINDING_INCOMPLETE"
    if not 0 <= confidence <= 1:
        return "CONFIDENCE_OUT_OF_RANGE"
    return None


def execute_tool(name: str, args: dict[str, Any], context: dict[str, Any]) -> Any:
    """只执行只读工具。写操作不在这里，必须走 write_guarded。"""
    if name == "read_context":
        return context.get(args.get("key", ""), "")
    raise ValueError(f"不支持的工具: {name}")
