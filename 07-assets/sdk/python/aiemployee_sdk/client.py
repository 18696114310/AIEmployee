"""对外入口：ask / report / attach。

三个原语对应三种用法，别混：
  ask    人驱动，问一句答一句，不占位子。
  report 系统上报事件，不等结果，只留痕。
  attach 挂到某个环节上，必要时阻塞着等一个裁决——这才是"在岗"。

Client 只做三件不重复的活：拼 run_id、映射异常、把岗位规则算成 Decision。
模型、prompt、闸门、账本全在服务端，这里不复制。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from .errors import (
    ConfigError,
    NotFoundError,
    PositionError,
    RequestTimeout,
    SDKError,
    ThrottledError,
    TransportError,
    UpstreamError,
)
from .models import Decision, Finding, Position
from .rules import verdict_for
from .transport import Transport

POSITION_TTL_S = 60.0
DEFAULT_ENDPOINT_ENV = "AIEMPLOYEE_ENDPOINT"
DEFAULT_KEY_ENV = "AIEMPLOYEE_API_KEY"


class Client:
    def __init__(
        self,
        endpoint: str = "",
        requester: str = "",
        api_key: str = "",
        project: str = "",
        timeout: float = 60.0,
        transport: Transport | None = None,
        position_ttl_s: float = POSITION_TTL_S,
    ) -> None:
        self.requester = requester
        self.project = project or requester
        self.timeout = float(timeout)
        self.api_key = api_key or os.getenv(DEFAULT_KEY_ENV, "")
        self.transport = transport or Transport(
            endpoint or os.getenv(DEFAULT_ENDPOINT_ENV, ""), self.api_key, self.timeout
        )
        self.position_ttl_s = position_ttl_s
        self._position_cache: dict[str, tuple[float, Position]] = {}

    # ---------- 装配 ----------

    @classmethod
    def from_env(cls, **kwargs: Any) -> "Client":
        """零依赖用法：四个环境变量配齐就能跑。

        AIEMPLOYEE_ENDPOINT / AIEMPLOYEE_API_KEY / AIEMPLOYEE_REQUESTER / AIEMPLOYEE_PROJECT
        """
        requester = kwargs.pop("requester", "") or os.getenv("AIEMPLOYEE_REQUESTER", "")
        if not requester:
            raise ConfigError("requester 未配置：传参或设 AIEMPLOYEE_REQUESTER", code="CONFIG_ERROR")
        return cls(requester=requester, **kwargs)

    @classmethod
    def from_config(cls, path: str | Path = "ai-employee.yaml", **kwargs: Any) -> "Client":
        """读接入锚点文件。json 直接读；yaml 需要 PyYAML（可选依赖）。"""
        target = Path(path)
        if not target.exists():
            raise ConfigError(f"接入配置不存在：{target}", code="CONFIG_ERROR")
        raw = target.read_text(encoding="utf-8")
        if target.suffix.lower() == ".json":
            spec = json.loads(raw)
        else:
            try:
                import yaml  # type: ignore
            except ImportError as exc:  # pragma: no cover - 取决于环境
                raise ConfigError(
                    "读 yaml 配置需要 PyYAML：pip install 'aiemployee-sdk[yaml]'，或改用 .json",
                    code="CONFIG_ERROR",
                ) from exc
            spec = yaml.safe_load(raw) or {}
        spec = spec.get("aiemployee") or spec
        requester = kwargs.pop("requester", "") or str(spec.get("project") or "")
        if not requester:
            raise ConfigError("配置里缺 project", code="CONFIG_ERROR")
        endpoint = kwargs.pop("endpoint", "") or str(spec.get("endpoint") or "")
        api_key = kwargs.pop("api_key", "") or os.getenv(
            str(spec.get("api_key_env") or DEFAULT_KEY_ENV), ""
        )
        return cls(
            endpoint=endpoint,
            requester=requester,
            api_key=api_key,
            project=str(spec.get("project") or requester),
            **kwargs,
        )

    # ---------- 自检 ----------

    def health(self) -> dict[str, Any]:
        return self.transport.call("GET", "/health", timeout=min(self.timeout, 10.0))

    def self_check(self, positions: tuple[str, ...] = ()) -> dict[str, Any]:
        """启动时跑一次：版本、专家、岗位对不对。不通过就别让进程起来。"""
        info = self.health()
        on_duty = info.get("positions") or []
        missing = [pid for pid in positions if pid not in on_duty]
        if missing:
            raise ConfigError(
                f"岗位不在册：{', '.join(missing)}；服务端现有 {', '.join(on_duty) or '无'}",
                code="POSITION_UNKNOWN",
            )
        return info

    # ---------- 岗位 ----------

    def position(self, position_id: str, *, refresh: bool = False) -> Position:
        """按 id 取岗位卡，缓存默认 60 秒。

        缓存不是为了省流量，是为了让改卡之后不用重启接入方进程。
        """
        cached = self._position_cache.get(position_id)
        now = time.monotonic()
        if cached and not refresh and now - cached[0] < self.position_ttl_s:
            return cached[1]
        try:
            data = self.transport.call("GET", f"/positions/{position_id}", timeout=min(self.timeout, 10.0))
        except NotFoundError as exc:
            raise PositionError(f"岗位卡不存在：{position_id}", code="POSITION_UNKNOWN") from exc
        card = Position.from_dict(data)
        self._position_cache[position_id] = (now, card)
        return card

    # ---------- 三原语 ----------

    def ask(
        self,
        question: str,
        *,
        expert: str = "",
        position: str = "",
        stage: str = "",
        context: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        budget: dict[str, Any] | None = None,
        run_id: str = "",
    ) -> Finding:
        """同步问答。带 position 时 expert 与问法都可以省，由岗位卡兜。

        传 run_id 就按它做幂等：同一笔业务重试不会重复烧 token。不传则每次新生成。
        """
        if not question.strip() and not position:
            raise ConfigError("question 为空且没有 position：没人知道要问什么", code="CONFIG_ERROR")
        if not expert and not position:
            raise ConfigError("expert 为空且没有 position", code="CONFIG_ERROR")
        run_id = run_id or self._run_id(position or "ask", stage or "")
        body = {
            "run_id": run_id,
            "requester": self.requester,
            "expert": expert or self.position(position).expert,
            "question": question.strip(),
            "context": self._context(context, payload),
            "mode": "sync",
            "budget": budget or {},
        }
        if position:
            body["position"] = position
            body["stage"] = stage or self.position(position).stage
        return Finding.from_dict(self._investigate(body))

    def report(
        self,
        event_type: str,
        data: dict[str, Any] | None = None,
        *,
        question: str = "",
        expert: str = "",
        position: str = "",
        stage: str = "",
        payload: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        callback_url: str | None = None,
    ) -> str:
        """上报一个事件，不等待结论。返回 run_id，想追就用 get(run_id)。

        fire-and-forget 不等于"发完不管"：结论落账本，异常要靠人回看。
        带 position 时问法由岗位卡渲染；否则必须显式给 question——
        expert 需要知道要回答什么，光有事件不算一个问题。
        """
        if not event_type:
            raise ConfigError("event_type 为空", code="CONFIG_ERROR")
        if not expert and not position:
            raise ConfigError("expert 为空且没有 position", code="CONFIG_ERROR")
        if not question.strip() and not position:
            raise ConfigError("report 需要 position（用岗位卡问法）或显式 question", code="CONFIG_ERROR")
        run_id = self._run_id(position or event_type, stage or "")
        # data 同时作为 payload 的兜底：岗位卡模板里的 {payload.x} 才取得到值。
        ctx = self._context(context, payload if payload is not None else (data or {}))
        ctx["event"] = {
            "type": event_type,
            "source": self.requester,
            "id": str((data or {}).get("id") or run_id),
            "time": (data or {}).get("time") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "data": data or {},
        }
        body = {
            "run_id": run_id,
            "requester": self.requester,
            "expert": expert or self.position(position).expert,
            "question": question.strip(),
            "context": ctx,
            "mode": "async",
            "callback_url": callback_url,
        }
        if position:
            body["position"] = position
            body["stage"] = stage or self.position(position).stage
        self.transport.call("POST", "/investigate", body, timeout=min(self.timeout, 15.0))
        return run_id

    def attach(
        self,
        position: str,
        *,
        payload: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        stage: str = "",
    ) -> "Gate":
        """挂到一个环节上。返回 Gate，用它 check() 拿裁决。

        with client.attach("nav-anomaly-review", payload=p) as gate:
            d = gate.check()
        """
        card = self.position(position)
        return Gate(self, card, payload=payload, context=context, stage=stage or card.stage)

    def get(self, run_id: str) -> Finding | None:
        """按 run_id 补查。超时之后该走这条，而不是重跑。"""
        body = self._fetch_run(run_id)
        return Finding.from_dict(body) if body else None

    # ---------- 内部 ----------

    def _run_id(self, prefix: str, stage: str) -> str:
        stem = f"{prefix}-{stage}" if stage and stage != prefix else prefix
        return f"{stem}-{uuid.uuid4().hex[:12]}"

    def _context(
        self, context: dict[str, Any] | None, payload: dict[str, Any] | None
    ) -> dict[str, Any]:
        ctx = dict(context or {})
        if payload is not None:
            ctx["payload"] = payload
        return ctx

    def _investigate(self, body: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        """同步调一次。重试只给能重试的错，超时改查不留重复 token。"""
        wait = timeout or self.timeout
        attempt = 0
        while True:
            try:
                return self.transport.call("POST", "/investigate", body, timeout=wait)
            except ThrottledError as exc:
                if attempt >= 1:
                    raise
                attempt += 1
                time.sleep(min(max(exc.retry_after, 0.5), 5.0))
            except UpstreamError:
                if attempt >= 2:
                    raise
                attempt += 1
                time.sleep(0.3 * attempt)
            except RequestTimeout:
                got = self._fetch_run(body["run_id"])
                if got is not None:
                    return got
                raise

    def _fetch_run(self, run_id: str) -> dict[str, Any] | None:
        try:
            body = self.transport.call(
                "GET", f"/investigate/{run_id}", timeout=min(self.timeout, 15.0)
            )
        except (NotFoundError, SDKError):
            return None
        if str(body.get("status") or "") == "pending":
            return None
        return body or None


class Gate:
    """一个岗位在某个环节上的把手。裁决来自岗位规则，不来自模型。"""

    def __init__(
        self,
        client: Client,
        card: Position,
        *,
        payload: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
        stage: str = "",
    ) -> None:
        self.client = client
        self.card = card
        self.payload = payload
        self.context = context
        self.stage = stage or card.stage
        self.decisions: list[Decision] = []

    def check(self, payload: dict[str, Any] | None = None, *, run_id: str = "") -> Decision:
        """跑一次并合成裁决。同一次 attach 可以 check 多笔，账本按 run_id 分开记。

        传 run_id 就按它做幂等——业务重跑同一笔时用业务单号，别重复花钱。
        """
        data = payload if payload is not None else self.payload
        ctx = self.client._context(self.context, data)
        ctx.setdefault(
            "task",
            {
                "position": self.card.id,
                "stage": self.stage,
                "acceptance": list(self.card.acceptance),
            },
        )
        run_id = run_id or self.client._run_id(self.card.id, self.stage)
        started = time.monotonic()
        # 岗位卡里写的 timeout_s 是这一步最多等多久，不是模型跑多久。
        wait = float(self.card.budget.get("timeout_s") or 0) or self.client.timeout
        try:
            raw = self.client._investigate(
                {
                    "run_id": run_id,
                    "requester": self.client.requester,
                    "expert": self.card.expert,
                    "question": "",
                    "position": self.card.id,
                    "stage": self.stage,
                    "context": ctx,
                    "mode": "sync",
                    "budget": {
                        k: v for k, v in (self.card.budget or {}).items() if k == "max_tokens"
                    },
                },
                timeout=wait,
            )
            finding = Finding.from_dict(raw)
        except (ThrottledError, UpstreamError, RequestTimeout, TransportError) as exc:
            # 只有"暂时拿不到结论"才降级。鉴权、配置、岗位不存在属于装上就跑不通，
            # 降成 review 只会把问题藏起来，所以让它们直接抛。
            finding = Finding(
                run_id=run_id,
                expert=self.card.expert,
                conclusion="",
                status="error",
                error_code=getattr(exc, "code", "SDK_ERROR"),
            )
            return self._degraded(finding, exc, started)

        values = {**finding.as_dict(), "degraded": False}
        verdict, rule = verdict_for(self.card.verdict_rules, values)
        decision = Decision(
            verdict=verdict,  # type: ignore[arg-type]
            reason=rule or "未命中任何规则，默认放行",
            finding=finding,
            rule=rule,
            needs_human=verdict == "review",
            run_id=finding.run_id or run_id,
            position=self.card.id,
            stage=self.stage,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        self.decisions.append(decision)
        return decision

    def _degraded(self, finding: Finding, exc: Exception, started: float) -> Decision:
        """模型没给出结论时怎么办，由岗位卡的 degrade 决定，不在 SDK 里偷偷兜底。"""
        policy = self.card.degrade or "escalate"
        if policy == "pass":
            verdict = "pass"
        elif policy == "block":
            verdict = "block"
        else:
            verdict = "review"
        decision = Decision(
            verdict=verdict,  # type: ignore[arg-type]
            reason=f"降级({policy})：{exc}",
            finding=finding,
            rule=f"degrade:{policy}",
            needs_human=verdict == "review",
            degrade_to=policy,
            degraded=True,
            run_id=finding.run_id,
            position=self.card.id,
            stage=self.stage,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        self.decisions.append(decision)
        return decision

    def __enter__(self) -> "Gate":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        # 不吞业务自己的异常：Gate 只负责给结论，不负责改写控制流。
        return False

    def __repr__(self) -> str:
        return f"<Gate {self.card.id}@{self.stage}>"
