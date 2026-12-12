id: {{id}}
# 岗位卡：回答"这个环节需要什么"，不是"这个人会什么"。
# 落点 07-assets/positions/<id>.yaml，项目按 id 引用，不复制正文。
name: {{name}}
project: {{project}}
stage: {{stage}}
# stage 是 项目.场景.环节，接入方 attach 时传同一个值；支持 order.* 一级通配。
expert: {{expert}}

# 四档权限，决定工牌、write_guarded 的风险等级、对方系统开多大的口子。
# read 只查询 / suggest 只写建议表 / draft 能起草变更 / act 才能执行。默认从 suggest 起步。
authority: suggest

# 这一步最多花多少。超时按 degrade 处理，不重试重跑。
budget:
  max_tokens: 4000
  timeout_s: 10

# 模型失败或超时时怎么办，必须显式写：
#   escalate 转人工（默认，两头都站得住）/ pass 放行但记 degraded / block 拒绝
degrade: escalate

# 业务只传 payload，问法住这里：改一次所有接入方同时生效。
question_template: |
  {{question}}

# 放行规则。只支持结构化三段式 {field, op, value}，op 限
# eq/neq/gt/gte/lt/lte/in/contains —— 与 policies/triggers.yaml 同款，不做表达式语言。
# 每个判定下可以写 all（全成立）或 any（任一成立），命中的第一个判定生效，顺序 block → review → pass。
# 能取到的字段：confidence / conclusion / evidence / proposed_change.<key> / degraded。
verdict_rules:
  block:
    all:
      - { field: proposed_change.executed, op: eq, value: true }
  review:
    any:
      - { field: confidence, op: lt, value: 0.6 }

# 合格标准。SOP 与验收同源，别在这里写只有人能看懂的话。
acceptance:
  - {{acceptance}}
