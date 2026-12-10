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

## 校验
`validate` 按以上规则算 id，检查重名与目录冲突；不合法直接 FAIL，不进 deploy。
