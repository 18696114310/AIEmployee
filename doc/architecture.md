# one-company 架构设计（待审批）

> 提交：2026-12-10　审批人：Owner　状态：待审批
>
> 依据：Owner 手绘层级图 `ai员工管理.drawio`、当前仓库结构、跨系统调用需求，以及四个开源项目的实现思路（AgentFlow、Bundl、Glorbo、Cocopilot）。
> 本文取代 `architecture-v2-proposal.md` 与上一版服务化方案，以本文件为定稿。上一版中的消费接入层适配器与 MCP 供给层不再保留，理由见第 2 节。
> 定稿约定：① 项目目录为 `10-projects/<project-id>/`，原 center 概念并入 project；② 事实源在定义层，所有通道与生成物 `source_of_truth: false`；③ 每项目 5 个部门，每部门 1 名部长 + n 名专家，两级到底；④ AI 是变数处理层，自动化系统才是主角；⑤ 跨系统调用由自建专家服务承担，撇开 Hermes。

## 1 目的

本文定义 one-company 的架构：以自动化系统为管理主体，用 AI 员工记录运行细节、质疑异常、推动改变，把原本靠人汇报的环节替换为结构化记录与例外上报。文档给出定义层、运行层、接入层、对外服务层的组成与调用关系，明确专家服务、资产池自动化、任务队列、授权审计四个机制的实现方式。面向 Owner 审批；审批通过后，实施人员按第 6 节接口建设 `expert-service`、`project-bootstrap` 等模块，并把现有 `inject.py`、`seat.py`、`onboard.py` 接到对应位置。

## 2 背景

仓库现状是三层分离：定义在本仓，任务状态在仓外 `taskdb.json`，运行副本在通道机身。组织为项目 → 5 个部门 → 每部门 1 名部长 + n 名专家。资产分散在 `06-experts/`（人格与专家卡）和 `07-assets/` 的 skills、memory、sop、tools 四个子目录，注册表在 `07-assets/registry/`。通道登记在 `interfaces.yaml`，飞书经 `inject.py` 注入 SOUL，web 经独立仓的 `sync_definitions.py` 生成 `config.json` 快照。

Owner 手绘层级图把关系画成五个方向：项目居中，消费接入层自上进入，资产池在左供复用，能力层在右供算力与状态，MCP 在下把机器人供给其他项目。多轮讨论明确了图中未表达的四点。第一，管理 AI 员工是手段，管理项目细节才是目的，AI 负责记录、质疑、改变变数。第二，自动化运行的系统（如投资管理系统）是主角，AI 只在变数出现时介入。第三，接入与供给可收敛到 Hermes API Server，但本轮决定撇开 Hermes，由本系统自建运行层以取得完全自主。第四，跨系统调用的边界是 AI 只给结论、不碰调用方的存储。

上一版按手绘图设计了消费接入层适配器与 MCP 供给层，现予撤销。撤销理由有两条。消费接入层的 `handle`/`render` 适配器与 MCP 的 `tools/list`/`tools/call` 供给，实质上是在自研一层协议转换；OpenAI 兼容的 HTTP API 已能同时承担内部通道接入和外部系统调用，再包一层只增加维护面。调用方需要的也不是一个工具函数，而是一个能带人格、技能、记忆对话并返回结构化结论的专家。据此，入口统一为专家服务提供的 OpenAI 兼容 HTTP 接口。

四个开源项目提供了可直接采用的实现。AgentFlow 把每个专家写成一个 `run(input)` 脚本，提供 HTTP 同步/异步执行、callback 回调、execution id 幂等、token 用量记账和 API key 鉴权，对应本设计要自建的专家服务运行层。Bundl 把 corpus 定义一次编译部署到多个运行时，区分 always-on 与 on-demand 技能，并提供 validate、simulate、deploy 三件套，对应本设计的资产池自动化。Glorbo 以全 markdown 文件为事实源，用 AGENT.md 写身份、权限、预算，以 peer-review gate 做质疑，以单一写通道加 append-only 审计强制授权，对应本设计的授权与质疑机制。Cocopilot 用任务队列让 agent 主动 claim 与 complete，配 context packs、审批与 SSE 推送，对应本设计的任务系统派活模式。四者没有覆盖的部分是项目细节结构与本仓的红线体系，仍需本仓自行定义。

## 3 术语

| 术语 | 英文/缩写 | 定义 |
|---|---|---|
| 项目 | Project | 独立业务机构，有目标、阶段、部门编制，如投资管理系统。 |
| 自动化系统 | Automated System | 已成熟、可自动运行的业务系统，是管理主体；AI 只在变数出现时介入。 |
| 部门 | Department | 项目下的固定编制，五个：总经办、综合部、市场部、产品部、研发部。 |
| 部长 | Minister | 部门负责人，每部门固定 1 名；负责排班、上岗、考核、要人，不承接任务。 |
| 专家 | Expert | 岗位说明书，可复用的资产之一，由专家卡与人格文件定义；负责任务交付与自检。 |
| 变数 | Variance | 自动化系统无法按既定流程处理的例外，包括异常、矛盾、风险、决策点与阻塞。 |
| 变数处理层 | Variance Layer | 由 AI 专家承担的处理层，负责记录变数、质疑异常、推动改变，不替代自动化系统的日常运行。 |
| 事实源 | Source of truth | 定义只住本仓库，任务状态只住任务系统，生成物与运行副本不回写本仓库。 |
| 资产池 | Asset Pool | 五类可复用定义：专家、技能、记忆、SOP、tool；住 `06-experts/` 与 `07-assets/`，项目只引用编号。 |
| 专家服务 | Expert Service | 自建的常驻 HTTP 服务，把专家装配成可调用的 run，对外提供 OpenAI 兼容接口与结构化结论返回。 |
| 装配器 | Assembler | 专家服务内部的组件，读取专家卡、人格、技能、记忆、SOP，产出 system prompt 与 tools 定义。 |
| 工具执行器 | Tool Executor | 接收模型给出的工具调用，执行并把结果回填给模型，直至产出结论。 |
| 单一写通道 | Single Write Channel | 所有写操作必须经过的模块，写前先落审计，禁止调用方绕过，对应本仓"写操作要授权"红线。 |
| 任务队列 | Task Queue | 任务以队列形式存放，专家主动 claim、complete，详见 5.4；状态住仓外任务库。 |
| 基线 | Baseline | 用于比较预期与实际的依据，含任务目标、验收标准、SOP、历史数据。 |
| 幽灵条目 | Ghost Entry | 注册表有记录而磁盘无对应目录的条目，或相反，由自检工具报告。 |

## 4 层级图

```mermaid
flowchart TB
  ROOT["one-company"]
  DEF["定义层 one-company 本仓"]
  RUN["运行层 自建"]
  EXT["接入与供给层 OpenAI 兼容 HTTP"]
  GOV["治理层"]
  ROOT --> DEF
  ROOT --> RUN
  RUN --> EXT
  DEF --> PROJ["10-projects 项目卡"]
  DEF --> ASSET["06-experts + 07-assets 资产池"]
  DEF --> STAF["08-staffing 在岗卡"]
  DEF --> REG["07-assets/registry 注册表"]
  RUN --> ES["expert-service 专家服务"]
  RUN --> PB["project-bootstrap 项目落盘工具"]
  RUN --> CAP["capability 模型与任务"]
  EXT --> IN["HTTP 入口 飞书 Web 其他项目"]
  GOV --> AUTH["授权与审计"]
  REG --> AUTH
```

分层依据：定义层是事实源，运行层执行推理与工具调用，接入层负责消费与供给，治理约束跨层生效。图中目录均为计划落点，尚未创建。

## 5 总架构图

```mermaid
flowchart LR
  U["使用者"] --> F["飞书"]
  U --> W["Web"]
  X["其他项目系统"] --> API["专家服务 HTTP API"]
  F --> API
  W --> API
  API -->|run_id 幂等| ES["expert-service"]
  ES -->|resolveAsset| A["资产池"]
  ES -->|invokeModel| C["能力层 模型"]
  ES -->|claim / complete| T["任务队列"]
  A --> D["定义层 本仓 YAML + markdown"]
  T --> DB["仓外 taskdb.json"]
  ES -->|FindingResult| X
  OWNER["Owner"] -->|维护定义| A
  AUTH["授权与审计"] -.->|写操作闸门| ES
  AUDIT["append-only 审计日志"] -.-> ES
```

主链路有两条。内部链路：使用者从飞书或 web 发消息 → 专家服务按会话键查在岗卡定位专家 → 从资产池取人格、技能、记忆、SOP 装配成请求 → 经能力层调用模型 → 结论经通道渲染返回。跨系统链路：投资管理系统遇到变数 → 组 `InvestigateRequest` 调专家服务 `/investigate` → 专家服务按 `expert` 装配并推理，用 `submit_finding` 收结构化结论 → 返回 `FindingResult` → 投资系统自行校验并落盘，专家服务不写调用方的任何数据。Owner 只维护定义层，运行层按定义生成结果，生成物不回写仓库。

### 5.1 项目即服务

```mermaid
flowchart TB
  P["项目 投资管理系统"] --> D1["部门 × 5"]
  D1 --> M["部长 × 1 管人"]
  D1 --> E["专家 × n 做事"]
  M -->|排班 上岗 考核| E
  E -->|交付 自检| T["任务系统"]
  P --> S["service.yaml 目标 阶段 编制 通道"]
```

项目服务按 id 隔离，一个项目一个实例。部长只管人，专家只做事，两级到顶。服务自身不存事实，资产从资产池取，任务状态写任务系统。项目上线写 `10-projects/<project-id>/service.yaml`，声明 id、名称、5 个部门、通道与状态；状态为 `closed` 的项目不再接收消息。`registerProject` 是唯一的上线入口。

### 5.2 专家服务运行层

```mermaid
flowchart LR
  HTTP["HTTP /investigate"] --> AUTH["API key + provision.yaml 鉴权"]
  AUTH --> ASM["assemble 装配"]
  ASM -->|人格 记忆 SOP| SYS["system prompt"]
  ASM -->|技能 schema| TOOLS["tools 列表"]
  SYS --> LLM["能力层 invokeModel"]
  TOOLS --> LLM
  LLM -->|submit_finding| RES["FindingResult"]
  RES --> LEDGER["execution 幂等 + token 记账"]
```

专家服务是常驻 HTTP 服务，唯一对外入口。装配器 `assemble()` 读定义层，产出 `system` 与 `tools`：人格、记忆规则、SOP 拼进 system，技能转成 function schema 进 tools，记忆内容按 scope 读出后拼进 system 尾部。工具执行器处理模型点名调用的工具，回填结果后再次请求模型。每次请求生成 execution id 作幂等键，token 用量记入账本。借鉴 AgentFlow：每个专家对应一个 `run(input)` 脚本，服务只负责调度、鉴权、记账；借鉴 Hermes 的 `expert-router` 思路，按请求参数 `expert` 追加人格段，而不改动 SOUL 文件，使一份 profile 能服务多个专家。

注意：AI 只给结论，`proposed_change` 字段只是建议。是否改变、如何落盘由调用方决定。

### 5.3 资产池与自动化维护

```mermaid
flowchart TB
  OWNER["Owner 写正文"] --> DEF["定义层 专家 技能 记忆 SOP tool"]
  DEF --> VAL["asset-add validate 起草与校验"]
  VAL --> SIM["simulate 影响面清单"]
  SIM --> GATE["Owner 回编号授权"]
  GATE --> DEP["deploy 落盘 + 注册"]
  DEP --> DEF
  DEF --> COMPILE["编译到运行时 system 与 tools"]
  COMPILE --> SVC["专家服务"]
```

资产正文住 `06-experts/` 与 `07-assets/` 的 skills、memory、sop、tools，注册表管编号、版本、归属与注入范围。维护流程借鉴 Bundl 的 validate、simulate、deploy 三件套：`validate` 由机器查重、算编号、复制模板、生成注册表草稿，并跑 `onboard.py` 做双向核对；`simulate` 反查 `used_by` 与在岗卡，列出将受影响的专家与项目；Owner 看变更清单与校验报告回编号；`deploy` 才写盘。技能区分 always-on 与 on-demand：身份、硬约束常驻 system，技能按任务相关性加载。正文、版本语义、授权、删除归 Owner，机器只做格式与一致性。

### 5.4 任务队列与变数采集

```mermaid
flowchart TB
  SYS["自动化系统运行"] --> EV["事件埋点 状态变更 交付 阻塞"]
  EV --> DB["仓外任务库 taskdb.json"]
  DB --> Q["任务队列"]
  Q -->|claim| E["专家"]
  E -->|complete| Q
  Q --> BASE["基线 目标 验收 SOP 历史值"]
  BASE --> J["peer-review 质疑闸门"]
  J -->|major critical| R["评审专家 approve revise block"]
  R -->|revise| E
  J -->|通过| DONE["结案 09-tasks 快照"]
```

任务系统借鉴 Cocopilot：改成任务队列，专家主动 claim 与 complete，每次状态变更、交付、阻塞都自动落一条结构化事件，替代人工汇报。质疑需要基线，任务目标、`acceptance`、SOP、历史值构成预期，采集的事件流构成实际，二者比对得到偏差。借鉴 Glorbo 的 peer-review gate：严重度为 major 或 critical 的结果自动路由给评审专家，裁决分 approve、revise、block 三种，revise 带意见打回原作者。注意：质疑宁可漏报不可误报，规则先筛、模型只复核高置信度疑点。

### 5.5 授权与审计

```mermaid
flowchart LR
  REQ["写操作请求"] --> GATE{"授权闸门"}
  GATE -->|低风险 自动| W["单一写通道"]
  GATE -->|高风险 起草| OWNER["Owner 回编号"]
  OWNER --> W
  W --> LOG["append-only 审计日志"]
  LOG --> VIEW["例外视图 Owner"]
```

借鉴 Glorbo 的单一写通道：所有对外或有副作用的操作强制走统一写模块，审计记录先落盘再执行写入，用 lint 规则禁止旁路直写。低风险变更自动通过，高风险变更由 AI 起草方案、列清影响与代价，Owner 回编号才放行。每条质疑与变更进任务系统，有认领与关闭状态。审计日志只读追加，供 Owner 的例外视图聚合展示异常、风险与历史趋势。本仓现有红线（状态不进 Git、工位不写人格、写操作授权）不改，由写通道在代码层强制。

## 6 接口

| 接口 | 提供方 | 调用方 | 方向 | 说明 |
|---|---|---|---|---|
| `/investigate` | 专家服务 | 投资系统等调用方 | HTTP POST | 借专家做调研，返回结构化结论 |
| `submit_finding` | 专家服务 | 模型 | function calling | 强制模型填固定结论结构 |
| `assemble` | 专家服务 | 内部 | 同步调用 | 读定义层，产出 system 与 tools |
| `validate` / `simulate` / `deploy` | asset-add | Owner、操作员 | 命令 | 资产起草、影响面、落盘 |
| `claim` / `complete` | 任务系统 | 专家 | 同步调用 | 领任务与交任务 |
| `createTask` | 能力层 | 项目服务 | 同步调用 | 写任务库并留痕 |
| `invokeModel` | 能力层 | 专家服务 | 同步调用 | 调云端或本地模型 |
| `setStaffing` | 项目服务 | 部长、Owner | 命令 | 换岗，改写在岗卡 |
| `registerProject` | 项目服务 | Owner、操作员 | 命令 | 上线或关闭一个项目服务 |

### 6.1 专家服务 POST /investigate

路径：`07-assets/services/expert-service/api.py`，端点 `POST /investigate`。

请求 `InvestigateRequest`：

| 字段 | 类型 | 含义 | 必填 |
|---|---|---|---|
| `run_id` | string | 幂等键，重复提交返回首次结果 | 是 |
| `requester` | string | 调用方项目 id，须在 `provision.yaml` 登记 | 是 |
| `expert` | string | 借哪个专家，如 `redteam`、`senior-dev` | 是 |
| `question` | string | 调研问题 | 是 |
| `context` | object | 调用方当前状态快照，只读，专家不改 | 否 |
| `mode` | enum | `sync` / `async` | 是 |
| `budget` | object | `max_tokens`、`timeout_s` | 否 |

返回 `FindingResult`：

| 字段 | 类型 | 含义 |
|---|---|---|
| `run_id` | string | 回传幂等键 |
| `expert` | string | 实际应答的专家 |
| `conclusion` | string | 结论 |
| `evidence` | string[] | 依据，引用来源或数据点 |
| `confidence` | float | 置信度，调用方可设阈值拒收 |
| `proposed_change` | object | 建议的改变，只建议不执行 |
| `usage` | object | input、output token 数 |
| `status` | enum | `ok` / `error` |

行为：校验 API key 与 `requester` 授权范围；查 execution id 幂等，命中则直接返回；调 `assemble` 装配 system 与 tools；经 `invokeModel` 发起带工具的对话；用 `tool_choice` 强制模型调用 `submit_finding`；校验结论结构，写 execution 记录与 token 账；返回 `FindingResult`。`mode=async` 时立即返回 `202` 与 `run_id`，调用方轮询或用 callback 取结果。

异常：`requester` 未授权返回 `REQUESTER_UNAUTHORIZED`；专家卡不存在返回 `EXPERT_CARD_MISSING`；重复 `run_id` 且参数不一致返回 `RUN_ID_CONFLICT`；超时返回 `BUDGET_EXCEEDED`；模型调用失败返回 `MODEL_ERROR` 且不改账本。

### 6.2 模型提交结论 submit_finding

路径：`07-assets/services/expert-service/tools.py`，function schema 名 `submit_finding`。

入参即 `FindingResult` 的 `conclusion`、`evidence`、`confidence`、`proposed_change` 四项，均为必填。

出参：服务端确认 `ack`，并把结论写入 execution 记录。

行为：模型在推理中调用本工具；服务端校验字段类型与必填项；缺字段或类型不符时返回校验错误，要求模型补齐，不视为完成；校验通过才结束本轮调研。用 function calling 强制结构，比让模型用自然语言输出 JSON 更可靠。

异常：字段缺失返回 `FINDING_INCOMPLETE`；`confidence` 超出 0 到 1 返回 `CONFIDENCE_OUT_OF_RANGE`。

### 6.3 资产维护 asset-add

路径：`07-assets/tools/asset-add/asset_add.py`，三个子命令 `validate`、`simulate`、`deploy`。

`validate --kind <类型> --name <英文名> [--scope] [--dept]`：按 `03-naming/schemas.md` 算合法 id，技能带 `@1.0.0`；查重；复制 `04-templates/` 的对应模板；生成 frontmatter 草稿与注册表草稿；跑 `onboard.py` 双向核对。出参为变更清单与 PASS/FAIL 报告，不落盘。

`simulate --id <编号>`：反查 `used_by` 与所有在岗卡，列将受影响的专家、项目、在岗卡。出参为影响面清单，不落盘。

`deploy --plan <计划文件>`：写目录、模板、注册表；`verified_at` 置当天；旧版留 `.bak`。

异常：重名返回 `ASSET_EXISTS`；校验 FAIL 返回 `VALIDATION_FAILED` 且不进 deploy；未回授权编号执行 deploy 返回 `UNAUTHORIZED`；技能升版时目录名带版本，需新建目录，禁止原地覆盖。

### 6.4 任务队列 claim / complete

路径：`07-assets/services/task-system/queue.py`，函数 `claim(worker: str) -> TaskReceipt | None`、`complete(task_id: str, result: TaskResult) -> bool`。

`claim`：入参 `worker` 为专家 id；出参为任务回执或空。行为：从队列取一条 `assigned` 或 `pending` 任务，置为 `in_progress`，写一条事件；一个任务同时只归一名专家。异常：无可用任务返回空，不报错。

`complete`：入参 `task_id` 与 `result`，`result` 含工件引用与自检结论；出参 `bool`。行为：写工件到仓外任务库，回一份快照到 `09-tasks/`；按严重度决定是否触发 peer-review 闸门；写完成事件。异常：任务状态非 `in_progress` 返回 `TASK_STATE_INVALID`；缺工件引用返回 `ARTIFACT_MISSING`。

### 6.5 单一写通道 write_guarded

路径：`07-assets/services/governance/write_channel.py`，函数 `write_guarded(op: WriteOp) -> WriteReceipt`。

入参 `WriteOp`：`target` 目标路径、`payload` 写入内容、`risk` 风险等级、`requester` 调用方、`authorization` 授权编号。

出参：`WriteReceipt { op_id, status, written_at }`。

行为：先查 `risk`，低风险直接进入下一步，高风险要求 `authorization` 非空且与授权记录匹配；审计日志先追加一条 `pending`；执行写入；再追加一条 `committed`。旁路直写由 lint 规则拦截。异常：高风险缺授权返回 `AUTHORIZATION_REQUIRED`；审计写失败返回 `AUDIT_WRITE_ERROR` 且不执行写入。

### 6.6 项目落盘 project-bootstrap

路径：`07-assets/tools/project-bootstrap/bootstrap.py`，命令 `bootstrap --spec <声明文件> [--dry-run | --apply]`。

入参声明文件含 `project`、`name`、`departments`（每部门 id 与专家列表）、`channels`、`mcp_grants`。

行为：解析声明 → 查专家卡是否在册、部门席位是否坐重、通道是否登记 → 生成 1 份项目卡与按部门生成的在岗卡草稿 → 调 `validate` 与 `simulate` → 等待 Owner 回编号 → `--apply` 写盘 → `registerProject` 上线。

异常：专家卡缺失返回 `EXPERT_CARD_MISSING`；部门专家数为 0 时不生成在岗卡；未授权执行 `--apply` 返回 `UNAUTHORIZED`。`project-bootstrap` 尚未创建，仓库现有的 `group_create.py` 把工位绑定飞书应用，限制 2 到 5 个工位且工位数等于专家数，不能满足本项目。

### 6.7 项目注册 registerProject

路径：`10-projects/<project-id>/service.yaml`，函数 `registerProject(spec: ProjectServiceSpec) -> bool`。

入参：`id` 与目录名一致、`name`、`departments` 五个部门 id、`channels` 通道列表、`status` 取值 `active`、`paused`、`closed`。出参 `bool`。

行为：项目上线先写 `service.yaml`；专家服务按项目 id 找到服务实例；项目关闭时改 `status` 为 `closed`，不再接收消息。

异常：`id` 与目录名不一致返回 `PROJECT_ID_MISMATCH`；对 `closed` 项目调用返回 `PROJECT_CLOSED`。

## 7 落地顺序

### 7.1 分阶段实施

| 阶段 | 内容 | 完成标准 |
|---|---|---|
| P0 打通 | 建 expert-service 骨架，接一个专家（建议 `redteam`），人格与边界拼 system，`submit_finding` 强制返回，手动发一条 `/investigate` 拿到结论单 | 结论单字段齐全，可人工核对 |
| P1 运行层 | 加 execution 幂等、`provision.yaml` 授权、token 记账、异步模式与 callback | 重复 run_id 不重复调用，账本与调用方对应 |
| P2 资产自动化 | 按 validate、simulate、deploy 三件套实现 asset-add，技能区分 always-on 与 on-demand | 新增一个技能只需填正文并对草稿点头 |
| P3 任务与质疑 | 任务队列改为 claim/complete，埋点产出事件流，接 peer-review 闸门 | 严重结果自动进评审，质疑有认领与关闭状态 |
| P4 治理 | 单一写通道、append-only 审计、Owner 例外视图 | 所有写操作可在审计日志中追溯 |

### 7.2 待定参数

1. P0 起步专家是否采用 `redteam`。该专家做否定性评审，适合质疑场景。
2. `provision.yaml` 授权哪些外部项目调用，以及各自可访问的项目与部门范围。
3. 同步还是异步起步。建议 P0 同步，P1 再补异步，降低首版复杂度。
4. 工具是否第一期上线。建议 P0、P1 只用 `context` 传材料，结论单稳定后再给只读工具写 schema。

### 7.3 采用开源项目的代价

| 采用项 | 获得 | 代价 |
|---|---|---|
| AgentFlow 思路 | HTTP 执行、幂等、计费、回调的实现范式 | 本仓需自建运行层；不引入其平台，无单管理员与明文密钥问题 |
| Bundl 思路 | validate、simulate、deploy 三件套，技能分级加载 | 需为本仓模板写草稿生成与双向核对逻辑 |
| Glorbo 思路 | peer-review 质疑闸门、单一写通道、append-only 审计 | 需在本仓定义严重度分级与授权编号规则 |
| Cocopilot 思路 | 任务队列 claim/complete、context packs、审批、SSE | 任务语义需与现有 `taskdb.json` 对齐，避免两套状态 |

注意：本仓红线由单一写通道在代码层强制，任何外部项目不能替代。跨系统调用中 AI 不写调用方存储，这条边界不因采用开源项目而改变。
