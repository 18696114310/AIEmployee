---
id: nav-audit@1.0.0
kind: sop
version: 1.0.0
source_of_truth: true
---

# 净值异常排查

这是一份给人看的编排菜单，不是自动执行脚本。人决定每步派给谁、看完结论才推进。

| step | expert | question | input_from |
|------|--------|----------|------------|
| 1 | redteam | 净值 {nav} 相对基线 {baseline} 是否构成异常？ | - |
| 2 | senior-dev | 查净值异常的根节点，给出可修复项 | 1 |
| 3 | reviewer | 复核前两步结论，给 approve / revise / block | 2 |

## 约定

- `input_from` 表示这一步要吃哪一步的结论，系统会把上一步结论塞进 `context.upstream`。
- `expert` 是建议派给谁，人可以在派单时改。
- 问题里的 `{nav}`、`{baseline}` 用建流程时填的 context 填值。
