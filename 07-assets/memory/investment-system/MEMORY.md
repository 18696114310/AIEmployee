---
id: investment-system@1.0.0
kind: memory
version: 1.0.0
scope: [investment-system]
source_of_truth: true
---

# 投资管理系统记忆

## 已知背景
- 该系统是自动化运行的主角，AI 只在变数出现时介入。
- 调用专家服务时只传状态快照，不接受 AI 回写自己的存储。

## 使用方式
装配时按 scope 匹配项目 id，命中则把本文件拼进 system 尾部。没有匹配的项目不注入。
