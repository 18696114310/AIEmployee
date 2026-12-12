# AIEmployee SDK

给业务系统用的一层薄封装：在某个环节挂住 AI，拿一个能直接执行的裁决。

## 它做什么，不做什么

| | 说明 |
|---|---|
| 做 | 拼 `run_id`、管复用、映射异常、按岗位规则把结论算成 `pass / review / block` |
| 不做 | 不产出模型能力、不持有 prompt、不记账、不改调用方数据——这些都在 expert-service 与本仓定义里 |
| 边界 | **不自造协议**。传输就是 HTTP + JSON，把 SDK 拆掉手写请求也能通 |

"占岗"这件事只能自动一半：SDK 这一侧全自动，业务系统那一侧必须在关键位置插一行 `attach()`。没有那一行，AI 只是被调用过，没有位子。

## 安装

只支持 Python 3.10+，运行时零第三方依赖。

```bash
# 从本仓装
pip install -e 07-assets/sdk/python

# 需要读 yaml 配置时
pip install -e "07-assets/sdk/python[yaml]"
```

不想装包也行，把 `aiemployee_sdk/` 目录拷进工程即可，它不依赖其他文件。

## 配置

优先用环境变量（零文件、零解析）：

```bash
AIEMPLOYEE_ENDPOINT=https://expert.example.com
AIEMPLOYEE_API_KEY=...          # 只放环境，不进仓库
AIEMPLOYEE_REQUESTER=investment-system
AIEMPLOYEE_PROJECT=investment-system
```

或者一份接入锚点 `ai-employee.yaml`，由 SDK 读、由你保管：

```yaml
project: investment-system
endpoint: https://expert.example.com
api_key_env: INVESTMENT_SYSTEM_API_KEY
positions: [nav-anomaly-review, daily-close-review]
```

```python
client = Client.from_config("ai-employee.yaml")
```

## 三个原语

```python
# 1. ask —— 人驱动，问一句答一句，不占位子
finding = client.ask("这笔调仓的收益率结论站得住吗", expert="redteam")
print(finding.conclusion, finding.confidence)

# 2. report —— 系统上报事件，不等结果，只留痕
run_id = client.report("nav.mismatch", {"nav": "1.02", "baseline": "1.00"},
                       position="daily-close-review")
client.get(run_id)   # 想追结论时再查，不阻塞主流程

# 3. attach —— 挂到环节上，拿裁决
with client.attach("nav-anomaly-review", payload={"nav": "1.0213"}) as gate:
    decision = gate.check()
    if decision.blocked:
        raise RuntimeError(f"AI 拦住了这一步：{decision.reason}")
    if decision.needs_human:
        queue_for_review(decision)
```

`attach` 是唯一叫得上"在岗"的原语。前两个不需要位子，也不会有人为你留位子。

`run_id` 默认自动生成（`{position}-{stage}-{随机}`）。业务会重跑同一笔时，把它换成业务单号传进去，服务端按 `run_id` 幂等，不会重复烧 token：

```python
decision = gate.check(run_id=f"nav-{anomaly['id']}")
```

## Decision 怎么读

```python
decision.verdict    # pass / review / block
decision.reason     # 命中的规则原文，或降级原因
decision.needs_human
decision.degraded   # True 表示这次结论不可当作依据
decision.finding    # 原始 Finding，四个字段一个没改
```

**`verdict` 不是模型给的。** 模型只给 `confidence` 和 `proposed_change`，放不放行由岗位卡里的 `verdict_rules` 算。这样"AI 认为什么"和"业务放不放"是两件事：规则可调、可审计，出问题能分清是规则错还是模型错。

## 降级

模型失败或超时时，按岗位卡的 `degrade` 走，SDK 不偷偷兜底：

| 取值 | 结果 | 适合 |
|---|---|---|
| `escalate`（默认） | `review` + `degraded=True` | 钱、不可逆动作 |
| `pass` | `pass` + `degraded=True` | 只读观察位 |
| `block` | `block` | 本来就是强制闸门 |

鉴权、配置、岗位不存在这类错误**不会**降级成 `review`——那只会把"装上就跑不通"藏成"AI 今天有点犹豫"，让它们直接抛。

超时也不重试。正确恢复是拿 `run_id` 去查（SDK 已内置这一步），重试只会重复烧 token。

## 启动自检

```python
client.self_check(("nav-anomaly-review",))   # 岗位不在册就抛 ConfigError
```

放在进程启动时跑，比上线后第一笔业务才发现位子是空的便宜得多。
