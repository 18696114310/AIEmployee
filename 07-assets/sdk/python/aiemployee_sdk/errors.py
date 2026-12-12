"""异常映射：服务端返回什么，调用方 try/except 抓什么。

每个异常自带 retryable 与 degrade_hint，调用方不必自己判断"这个错要不要重试"。
鉴权与配置类错误不可重试，也不该降级——那是装上就跑不通的问题，越早炸越好。
"""
from __future__ import annotations

from typing import Any


class SDKError(Exception):
    """所有 SDK 异常的父类。code 取服务端返回的 code，取不到用本地判断。"""

    code = "SDK_ERROR"
    retryable = False
    degrade_hint = "raise"

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        status: int | None = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.code
        self.status = status
        self.detail = detail

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class ConfigError(SDKError):
    """端没配、key 没配、岗位卡缺字段。启动自检时就该暴露。"""

    code = "CONFIG_ERROR"


class AuthError(SDKError):
    """401，key 不对。不重试，不放行。"""

    code = "REQUESTER_UNAUTHORIZED"


class ScopeError(SDKError):
    """403，专家 / 项目 / 环节不在授权范围。不重试，不放行。"""

    code = "SCOPE_DENIED"


class PositionError(SDKError):
    """岗位卡不存在，或与环节、专家对不上。"""

    code = "POSITION_ERROR"


class IdempotencyError(SDKError):
    """409，同一 run_id 用了不同请求体。不该靠重试解决。"""

    code = "RUN_ID_CONFLICT"


class NotFoundError(SDKError):
    """404，没有这次 run_id。可能是账本被清过。"""

    code = "RUN_ID_UNKNOWN"


class ThrottledError(SDKError):
    """429，命中闸门。按 retry_after 重试一次，仍失败走降级。"""

    code = "GATE_THROTTLED"
    retryable = True

    def __init__(self, message: str, *, retry_after: float = 0.0, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class UpstreamError(SDKError):
    """502 等上游失败。退避重试，仍失败走降级。"""

    code = "MODEL_ERROR"
    retryable = True


class TransportError(SDKError):
    """连不上。可重试，但更可能是网络或地址写错。"""

    code = "TRANSPORT_ERROR"
    retryable = True


class RequestTimeout(SDKError):
    """请求超时。特意标成不可重试：正确恢复是拿 run_id 去查，不是再跑一遍烧 token。"""

    code = "REQUEST_TIMEOUT"
    retryable = False


# 服务端 code -> 异常类。表里没有的落到 UpstreamError，宁可重试也不要静默吞掉。
_BY_CODE: dict[str, type[SDKError]] = {
    "REQUESTER_UNAUTHORIZED": AuthError,
    "EXPERT_NOT_ALLOWED": ScopeError,
    "PROJECT_NOT_ALLOWED": ScopeError,
    "STAGE_NOT_ALLOWED": ScopeError,
    "POSITION_REQUIRED": PositionError,
    "POSITION_UNKNOWN": PositionError,
    "POSITION_EXPERT_MISMATCH": PositionError,
    "EXPERT_CARD_MISSING": PositionError,
    "QUESTION_REQUIRED": PositionError,
    "RUN_ID_CONFLICT": IdempotencyError,
    "RUN_ID_UNKNOWN": NotFoundError,
}


def from_response(status: int, body: Any, headers: dict[str, str] | None = None) -> SDKError | None:
    """2xx 返回 None；其余按 code 造异常。"""
    if 200 <= status < 300:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        code = str(detail.get("code") or "")
        message = str(detail.get("message") or code or f"HTTP {status}")
    else:
        code = ""
        message = str(detail or (body.get("raw") if isinstance(body, dict) else "") or f"HTTP {status}")
    if status == 429:
        raw = ""
        if headers:
            raw = headers.get("Retry-After") or headers.get("retry-after") or ""
        try:
            retry_after = float(raw or (detail or {}).get("retry_after_s") or 0)
        except (TypeError, ValueError):
            retry_after = 0.0
        return ThrottledError(message, code=code or "GATE_THROTTLED", status=status, detail=detail, retry_after=retry_after)
    if status == 401:
        return AuthError(message, code=code, status=status, detail=detail)
    if status == 403:
        return ScopeError(message, code=code, status=status, detail=detail)
    if status == 404:
        return NotFoundError(message, code=code, status=status, detail=detail)
    if status == 409:
        return IdempotencyError(message, code=code, status=status, detail=detail)
    if status == 400:
        cls = _BY_CODE.get(code, SDKError)
        if cls is SDKError:
            return SDKError(message, code=code or "BAD_REQUEST", status=status, detail=detail)
        return cls(message, code=code, status=status, detail=detail)
    return UpstreamError(message, code=code or f"HTTP_{status}", status=status, detail=detail)
