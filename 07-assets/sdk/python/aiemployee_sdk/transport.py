"""传输层：只用标准库，零第三方依赖。

故意不自造协议：走的就是 expert-service 的 HTTP + JSON，拆掉 SDK 手写 curl 也能通。
这样判断"这是封装还是私有协议"有一个硬标准——SDK 没了，对方的集成不该碎。
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from .errors import RequestTimeout, TransportError, from_response

DEFAULT_TIMEOUT = 60.0


@dataclass
class Response:
    status: int
    body: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


def _json(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {"raw": raw.decode("utf-8", errors="replace")}
    return data if isinstance(data, dict) else {"data": data}


class Transport:
    """一个 endpoint + 一把 key。路径拼在 endpoint 后面。"""

    def __init__(self, endpoint: str, api_key: str = "", timeout: float = DEFAULT_TIMEOUT) -> None:
        base = (endpoint or "").strip().rstrip("/")
        # 允许直接贴 /investigate 地址：少一次"到底填哪个"的沟通成本。
        for suffix in ("/investigate", "/positions", "/health"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        self.endpoint = base
        self.api_key = api_key
        self.timeout = float(timeout)

    def url(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        return self.endpoint + path

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Response:
        if not self.endpoint:
            raise TransportError("endpoint 为空", code="TRANSPORT_ERROR")
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url(path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                return Response(int(resp.status), _json(resp.read()), dict(resp.headers))
        except urllib.error.HTTPError as exc:
            return Response(int(exc.code), _json(exc.read()), dict(exc.headers or {}))
        except (TimeoutError, socket.timeout) as exc:
            raise RequestTimeout(f"请求超时：{method} {path}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise RequestTimeout(f"请求超时：{method} {path}") from exc
            raise TransportError(f"连不上 expert-service：{exc.reason}") from exc

    def call(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """非 2xx 一律抛对应异常，调用方不用每次判 status。"""
        resp = self.request(method, path, payload, timeout=timeout)
        err = from_response(resp.status, resp.body, resp.headers)
        if err is not None:
            raise err
        return resp.body
