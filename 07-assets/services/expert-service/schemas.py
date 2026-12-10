"""请求与返回结构。FindingResult 就是模型必须提交的结论单。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class InvestigateRequest(BaseModel):
    run_id: str
    requester: str
    expert: str
    question: str
    context: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["sync", "async"] = "sync"
    budget: dict[str, Any] = Field(default_factory=dict)
    # 异步回调地址；设计稿留了 callback 一路，这里补上注册入口。
    callback_url: str | None = None


class FindingPayload(BaseModel):
    """submit_finding 的四项必填内容。"""

    conclusion: str
    evidence: list[str]
    confidence: float
    proposed_change: dict[str, Any]


class FindingResult(BaseModel):
    run_id: str
    expert: str
    conclusion: str
    evidence: list[str]
    confidence: float
    proposed_change: dict[str, Any]
    usage: dict[str, int] = Field(default_factory=dict)
    status: Literal["ok", "error"] = "ok"


class ErrorResult(BaseModel):
    run_id: str
    expert: str = ""
    conclusion: str = ""
    evidence: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    proposed_change: dict[str, Any] = Field(default_factory=dict)
    usage: dict[str, int] = Field(default_factory=dict)
    status: Literal["error"] = "error"
    error_code: str = ""
