---
id: {{id}}
kind: expert
name: {{name}}
version: 1.0.0
expertise: []
used_by: []
status: active
model: ''
source_of_truth: true
---

# {{name}}

## 职责
（写清楚这个专家做什么、不做什么。）

## 输入
- `question`：
- `context`：调用方状态快照，只读。

## 输出
通过 `submit_finding` 提交结论、依据、置信度、建议。

## 边界
不写调用方的存储；不替调用方做决定。
