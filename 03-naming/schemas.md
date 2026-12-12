# 命名规则

## 专家
`<英文名>`，全小写，单词间用连字符。例：`redteam`、`senior-dev`、`reviewer`。目录名与 id 一致。

## 技能
`<英文名>@<主版本>.<次版本>.<补丁>`。例：`variance-triage@1.0.0`。升版必须新建目录，禁止原地覆盖。

## 记忆、SOP、tool
命名同技能：`<英文名>@<版本>`。记忆额外带 `scope`，写明可注入的项目 id。

## 项目
`<project-id>`，全小写连字符，与 `10-projects/<project-id>/` 目录名一致。

## 在岗卡
`08-staffing/<project-id>/<dept-id>.yaml`，部门 id 取五个固定值之一：总经办 `gm`、综合部 `general`、市场部 `market`、产品部 `product`、研发部 `rd`。

## 岗位
`<英文名>`，全小写连字符，落点 `07-assets/positions/<id>.yaml`。一个环节一张卡，按 id 被项目和接入方引用，**不带版本后缀**——位子的权限升级是覆盖写，不是并存新旧两版。
文件名与卡里的 `id` 必须一致；`stage` 用 `<project>.<场景>.<环节>`，需要覆盖一族环节时只允许末尾一级通配（如 `nav.*`）。

## 校验
`validate` 按以上规则算 id，检查重名与目录冲突；不合法直接 FAIL，不进 deploy。
