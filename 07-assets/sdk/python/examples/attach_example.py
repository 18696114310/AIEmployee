# 这段代码是给投资系统看的样例：接入只改三处，不动它自己的架构。
# 1) 启动时建一个 client；2) 在关键环节插 attach；3) 按裁决决定放行还是转人。
from __future__ import annotations

from aiemployee_sdk import Client, Decision

# 唯一一处全局配置。key 走环境变量，不落代码。
client = Client.from_config("ai-employee.yaml")


def on_startup() -> None:
    # 位子是空的就别让进程起来：比跑到第一笔业务才发现便宜。
    client.self_check(("nav-anomaly-review", "daily-close-review"))


def before_anomaly_escalation(anomaly: dict) -> Decision:
    """净值异常升级到人之前，先过一个复核位。

    这就是"预留岗位"落到代码里的样子：一行 attach，一个 if。
    """
    with client.attach("nav-anomaly-review", payload=anomaly) as gate:
        decision = gate.check()

    if decision.blocked:
        # AI 声称要执行改动，或违反岗位规则：不升级，直接进人工待办。
        raise PermissionError(f"复核拦截：{decision.reason}")
    if decision.needs_human:
        # 拿不准，转人。业务照常继续，不因为 AI 犹豫就停盘。
        notify_human(anomaly, decision)
    return decision


def after_close(summary: dict) -> None:
    """收盘复盘是观察位：只要留痕，不阻塞任何流程。"""
    client.report("nav.daily_close", summary, position="daily-close-review")


def notify_human(anomaly: dict, decision: Decision) -> None:
    """调用方自己的通知渠道。SDK 不碰这里——呈现通道不产生事实。"""
    print(f"[待人工复核] {anomaly.get('id')} 理由：{decision.reason}")
    print("AI 结论：", decision.finding.conclusion)
    print("依据：", "；".join(decision.finding.evidence))
