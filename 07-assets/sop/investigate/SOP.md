---
id: investigate@1.0.0
kind: sop
version: 1.0.0
source_of_truth: true
---

# 调研流程

1. 读请求的 `question` 和 `context`，确认要回答的是什么。
2. 对照基线找偏差：目标、验收标准、SOP、历史值。
3. 证据不足时不要补猜测，直接说证据不足。
4. 用 `submit_finding` 提交四项：结论、依据、置信度、建议的改变。
5. 建议只描述该改什么，不执行，也不写调用方的存储。
