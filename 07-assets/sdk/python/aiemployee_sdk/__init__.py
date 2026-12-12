"""AIEmployee SDK：让业务系统在某个环节挂住 AI，并拿到一个能直接执行的裁决。

定位说清楚，免得当错用：
  - 它不负责让 AI 变聪明，专家能力在服务端与本仓定义里。
  - 它不自造协议，传输就是 HTTP + JSON；拆掉它手写请求也能通。
  - 它能自动的是"接入"和"取裁决"；占位子那一半要业务系统自己插一行 attach()。
"""

from .client import Client, Gate
from .errors import (
    AuthError,
    ConfigError,
    IdempotencyError,
    NotFoundError,
    PositionError,
    RequestTimeout,
    SDKError,
    ScopeError,
    ThrottledError,
    TransportError,
    UpstreamError,
)
from .models import Decision, Finding, Position
from .rules import verdict_for

__version__ = "0.1.0"

__all__ = [
    "Client",
    "Gate",
    "Finding",
    "Decision",
    "Position",
    "verdict_for",
    "SDKError",
    "ConfigError",
    "AuthError",
    "ScopeError",
    "PositionError",
    "IdempotencyError",
    "NotFoundError",
    "ThrottledError",
    "UpstreamError",
    "TransportError",
    "RequestTimeout",
    "__version__",
]
