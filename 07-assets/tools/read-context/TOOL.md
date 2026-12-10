---
id: read-context@1.0.0
kind: tool
version: 1.0.0
source_of_truth: true
readonly: true
---

# read_context

只读工具。返回调用方传进来的 `context` 快照中指定 key 的值。

- 入参：`key` 字符串。
- 出参：对应值；key 不存在返回空。
- 禁止写操作：本工具不得修改任何文件或调用方的存储。
