"""模型协议适配器：把统一的 ModelConfig 变成一次结论单调用。

新增模型时先看协议：
- 兼容 OpenAI /chat/completions 的模型只加 models.yaml 卡片，不改这里；
- 其他协议实现 complete 的适配器，并在 PROVIDERS 注册一行即可。
"""
from __future__ import annotations

import json
from typing import Any, Protocol

import httpx

from model_config import ModelConfig
from tools import SUBMIT_FINDING_SCHEMA, execute_tool

TOOL_NAME = "submit_finding"
MAX_TOOL_ROUNDS = 6
FINDING_STYLE_GUIDE = (
    "结论单写法要求：\n"
    "1. conclusion 第一句先给明确判定（通过 / 不通过 / 需人工复核 / 依据不足），再用不超过两句说明核心理由；不要复述问题原文；\n"
    "2. evidence 写 2 至 4 条核查要点：引用上下文里的具体数值或事实，缺什么写缺什么，不要只写“某字段已提供”；\n"
    "3. proposed_change.action 写清下一步可执行的动作与责任方，executed 必须为 false；\n"
    "4. confidence 表示现有依据的充分度（0 到 1），不是通过概率。"
)
KEY_LABELS = {
    "article_id": "文章编号",
    "generation_run_id": "生成版本",
    "script_id": "脚本编号",
    "draft_id": "草稿编号",
    "state": "当前状态",
    "upstream": "上游结论",
    "nav": "净值",
    "baseline": "基线",
    "metrics": "效果记录",
    "profile": "账号画像",
    "candidates": "候选选题",
    "payload": "任务载荷",
    "gate_checks": "机器闸门结果",
    "recent_topics": "最近选题",
    "tuning": "调优配置",
    "window_days": "统计窗口天数",
}
KEY_ORDER = (
    "article_id", "generation_run_id", "script_id", "draft_id", "state",
    "upstream", "nav", "baseline", "metrics", "profile", "candidates",
    "payload", "gate_checks", "recent_topics", "tuning", "window_days",
)

HTTP_ERROR_HINTS = {
    400: "请求参数不被模型接口接受",
    401: "API key 无效或未授权",
    402: "账户余额不足",
    403: "无权访问该模型",
    404: "接口地址或模型名不存在",
    429: "请求过于频繁或额度受限",
    500: "模型服务内部错误",
    502: "模型服务网关错误",
    503: "模型服务暂不可用",
}


class ModelProvider(Protocol):
    async def complete(
        self,
        cfg: ModelConfig,
        system: str,
        tools: list[dict[str, Any]],
        question: str,
        context: dict[str, Any],
        budget: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]:
        ...


def _fmt_context_value(value: Any) -> str:
    if value is None or value == "":
        return "未提供"
    if isinstance(value, (dict, list, tuple)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    else:
        text = " ".join(str(value).split())
    return text if len(text) <= 80 else text[:77] + "…"


def _describe_context(context: dict[str, Any]) -> list[str]:
    """把上下文按人类读得懂的方式写出来；未知键保留 context.键名=值。"""
    ordered = [k for k in KEY_ORDER if k in context]
    ordered += sorted(k for k in context if k not in KEY_ORDER)
    facts: list[str] = []
    for key in ordered:
        value = context[key]
        label = KEY_LABELS.get(key)
        if label:
            facts.append(f"{label} {_fmt_context_value(value)}")
        else:
            facts.append(f"context.{key}={_fmt_context_value(value)}")
    return facts


def _mock(
    question: str, context: dict[str, Any], system: str
) -> tuple[dict[str, Any], dict[str, int]]:
    """离线可跑：按结论单统一写法给一条确定性结论，便于验证整条链路。"""
    facts = _describe_context(context)
    conclusion = (
        "依据不足：现有上下文缺少可直接核对的具体材料，"
        "暂不能判定是否合格，建议补齐依据后复核。"
    )
    if facts:
        shown = "，".join(facts[:8])
        if len(facts) > 8:
            shown += " 等"
        evidence = [
            f"1. 已有信息：{shown}。",
            "2. 缺失依据：现有上下文未提供本步骤判断所需的完整材料"
            "（如候选清单、原文内容、指标数值或基线数据），无法验证判断条件。",
            "3. 处理建议：补齐上述材料后重新派单复核；本次只提交结论单，未执行任何改动。",
        ]
    else:
        evidence = [
            "1. 缺失依据：本次未提供任务上下文，没有可核对的数据点。",
            "2. 处理建议：补齐本步骤判断所需材料后重新派单复核；本次只提交结论单，未执行任何改动。",
        ]
    finding = {
        "conclusion": conclusion,
        "evidence": evidence,
        "confidence": 0.72,
        "proposed_change": {"action": "补齐判断所需的具体依据后重新派单复核", "executed": False},
    }
    usage = {
        "input_tokens": len(system) // 4 + len(question) // 4,
        "output_tokens": 120,
    }
    return finding, usage


class MockProvider:
    async def complete(
        self,
        cfg: ModelConfig,
        system: str,
        tools: list[dict[str, Any]],
        question: str,
        context: dict[str, Any],
        budget: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]:
        return _mock(question, context, system)


def _http_error(cfg: ModelConfig, resp: httpx.Response) -> ValueError:
    hint = HTTP_ERROR_HINTS.get(resp.status_code, "模型接口返回错误")
    detail = ""
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or "")
        elif err:
            detail = str(err)
        detail = detail or str(data.get("message") or data.get("detail") or "")
    if not detail:
        detail = (resp.text or "").strip()
    if cfg.api_key:
        detail = detail.replace(cfg.api_key, "***")
    detail = " ".join(detail.split())
    if len(detail) > 200:
        detail = detail[:197] + "…"
    message = f"模型「{cfg.name}」调用失败（HTTP {resp.status_code}）：{hint}"
    return ValueError(f"{message}。上游信息：{detail}" if detail else message)


def _missing_config_error(cfg: ModelConfig, field: str) -> ValueError:
    if field == "base_url":
        hint = (
            f"请设置环境变量 {cfg.base_url_env}"
            if cfg.base_url_env
            else "请在模型卡填写 route.base_url"
        )
        return ValueError(f"模型「{cfg.name}」未配置接口地址：{hint}")
    env_name = cfg.api_key_env or "MODEL_API_KEY"
    return ValueError(f"模型「{cfg.name}」未配置密钥：请在 .env 设置 {env_name}")


class OpenAICompatibleProvider:
    async def complete(
        self,
        cfg: ModelConfig,
        system: str,
        tools: list[dict[str, Any]],
        question: str,
        context: dict[str, Any],
        budget: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]:
        return await _openai_compatible(cfg, system, tools, question, context, budget)


async def _openai_compatible(
    cfg: ModelConfig,
    system: str,
    tools: list[dict[str, Any]],
    question: str,
    context: dict[str, Any],
    budget: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    if not cfg.base_url:
        raise _missing_config_error(cfg, "base_url")
    if not cfg.api_key:
        raise _missing_config_error(cfg, "api_key")

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {
            "role": "user",
            "content": (
                f"问题：{question}\n状态快照：{json.dumps(context, ensure_ascii=False)}"
                f"\n\n{FINDING_STYLE_GUIDE}"
            ),
        },
    ]
    tools = tools or [SUBMIT_FINDING_SCHEMA]
    timeout = float(budget.get("timeout_s", 60))
    max_tokens = int(budget.get("max_tokens") or 0)
    usage = {"input_tokens": 0, "output_tokens": 0}

    async with httpx.AsyncClient(timeout=timeout) as client:
        # 同一 run_id 的多轮对话串行；只读工具回填后再请求模型，直到 submit_finding。
        for _ in range(MAX_TOOL_ROUNDS):
            payload: dict[str, Any] = {
                "model": cfg.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": {"type": "function", "function": {"name": TOOL_NAME}},
            }
            # 上限要传给模型，不能只记在账本上等下一笔再拦。
            if max_tokens > 0:
                payload["max_tokens"] = max_tokens
            try:
                resp = await client.post(
                    f"{cfg.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {cfg.api_key}"},
                    json=payload,
                )
            except httpx.TimeoutException as exc:
                raise ValueError(f"模型「{cfg.name}」调用超时（{timeout:g} 秒）") from exc
            except httpx.HTTPError as exc:
                raise ValueError(f"模型「{cfg.name}」连接失败：{type(exc).__name__}") from exc
            if resp.status_code >= 400:
                raise _http_error(cfg, resp)
            try:
                body = resp.json()
            except ValueError as exc:
                raise ValueError(f"模型「{cfg.name}」返回了无法解析的响应") from exc
            raw = body.get("usage") or {}
            usage = {
                "input_tokens": usage["input_tokens"] + raw.get("prompt_tokens", 0),
                "output_tokens": usage["output_tokens"] + raw.get("completion_tokens", 0),
            }
            try:
                message = body["choices"][0]["message"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError(f"模型「{cfg.name}」响应缺少 choices[0].message") from exc
            calls = message.get("tool_calls") or []
            target = next(
                (c for c in calls if c.get("function", {}).get("name") == TOOL_NAME), None
            )
            if target is not None:
                try:
                    return json.loads(target["function"]["arguments"]), usage
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"模型「{cfg.name}」提交的结论单不是合法 JSON") from exc
            messages.append({"role": "assistant", "content": message.get("content") or ""})
            for call in calls:
                name = call.get("function", {}).get("name", "")
                try:
                    args = json.loads(call.get("function", {}).get("arguments") or "{}")
                except ValueError as exc:
                    raise ValueError(f"模型「{cfg.name}」返回的工具参数不是合法 JSON") from exc
                result = execute_tool(name, args, context)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
    raise ValueError(f"模型「{cfg.name}」在 {MAX_TOOL_ROUNDS} 轮内未调用 {TOOL_NAME}")


PROVIDERS: dict[str, ModelProvider] = {
    "mock": MockProvider(),
    "openai-compatible": OpenAICompatibleProvider(),
}
PROVIDER_ALIASES = {
    "local": "openai-compatible",
    "cloud": "openai-compatible",
}


def get_provider(backend: str) -> ModelProvider:
    key = str(backend or "").lower()
    key = PROVIDER_ALIASES.get(key, key)
    provider = PROVIDERS.get(key)
    if provider is None:
        raise ValueError(f"不支持的模型协议：{backend}")
    return provider
