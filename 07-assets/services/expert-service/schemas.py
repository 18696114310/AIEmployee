"""请求与返回结构。FindingResult 就是模型必须提交的结论单。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class InvestigateRequest(BaseModel):
    run_id: str
    requester: str
    expert: str
    # 替哪个项目做这次调研。空表示就是 requester 自己的项目。
    # 分开是因为有中间调用方（内部 web）替投资系统发请求，归属要落回投资项目。
    project: str = ""
    # 可空：带 position 时由岗位卡的 question_template 用 context.payload 渲染。
    question: str = ""
    context: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["sync", "async"] = "sync"
    budget: dict[str, Any] = Field(default_factory=dict)
    # 异步回调地址；设计稿留了 callback 一路，这里补上注册入口。
    callback_url: str | None = None
    # 岗位与环节。默认空，老调用方不传即按原样执行，契约不破。
    position: str = ""
    stage: str = ""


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
    # 置信度低于复核线时自动建的任务号；空表示这次不需要人复核。
    review_task_id: str = ""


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
