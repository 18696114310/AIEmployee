# AIEmployee

一人公司：Owner + N 个 AI 员工。本项目管理 AI 员工的定义、工作与对外供给，并通过 AI 员工把项目细节变成结构化记录，替代人工汇报。

## 定位

自动化运行的业务系统（如投资管理系统）是主角，AI 员工是变数处理层：平时只留运行痕迹，遇到异常、矛盾、风险时提出质疑并推动改变。人只在 AI 升级上来的例外处出现。

## 三个目标

1. **管员工**：谁是谁、坐哪个部门、会什么、能读什么、不能做什么。
2. **管工作**：任务给谁、怎么算合格、进度记在哪、做完留什么档。
3. **供员工**：别的系统按标准接口调用本仓定义的专家，拿结论后自行落盘；AI 不写调用方的数据。

## 运行

**容器（推荐）**

```bash
cp .env.example .env                          # 填调用方密钥与模型地址
docker compose pull && docker compose up -d    # 控制台 :8000，专家服务在内部 8765，updater 待命
```

之后的更新不必再登宿主机：控制台「设置 → 版本」里点「立即更新」即可。

镜像由 `.github/workflows/docker.yml` 在推到 main 时构建，发布到 `ghcr.io/18696114310/aiemployee`。控制台「设置 → 版本」拿当前 tag 去问仓库，比对镜像标签里的 commit，有新版页面上直接点「立即更新」。

容器换不掉自己的镜像，所以那一步由 `updater` 容器代做（`ops/updater/updater.py`，见 compose 里同名服务）：控制台只往 `data` 卷写一个请求文件就返回，updater 执行 `docker compose pull` 和 `up -d`，把进度写回状态文件，页面轮询到结果后自动刷新。只有这一个容器挂 `docker.sock`，web 进程拿不到宿主机权限。重建期间页面会断开十几秒，属于预期。

要它自己跟新，`.env` 里写 `APP_AUTO_UPDATE=true`，updater 每 10 分钟拉一次。想退回手工更新，把 `AIEMPLOYEE_UPDATE_MODE` 设成 `manual`，页面就会显示宿主机要执行的两行命令。

专家卡、注册表、排班、项目与 `/data` 都挂在卷上，第一次创建时从镜像内容播种，之后换镜像不会覆盖。

**本机直接跑**

```bash
pip install -r requirements.txt
python -m uvicorn gateway:app --app-dir web --port 8000
```

这时版本来自 git，检查更新问远端，更新做快进合并。

## 文档

- [架构设计](doc/architecture.md)：定义层、运行层、接入与供给层、治理层的组成与调用关系，含专家服务、资产池自动化、任务队列、授权审计四个机制，以及接口定义与落地顺序。当前状态：待审批。

## 目录规划

架构文档中的规划落点，尚未全部创建：

| 目录 | 内容 |
|---|---|
| `10-projects/` | 项目卡 `service.yaml` 与需求声明 |
| `06-experts/` | 专家卡与人格文件 |
| `07-assets/` | 技能、记忆、SOP、tool 及注册表 |
| `08-staffing/` | 在岗卡：部门与专家的绑定 |
| `07-assets/services/` | 专家服务、任务系统、治理模块 |
| `07-assets/tools/` | asset-add、project-bootstrap 等工具 |
| `ops/` | 容器外的运维进程：`updater` 拉镜像并重建，是唯一挂 `docker.sock` 的容器 |
| `13-checks/` | 开工前、进行中、交付时、关闭后四道检查 |

## 当前状态

架构设计待 Owner 审批。审批通过后按文档第 7 节 P0 至 P4 的顺序实施：先打通一个专家的跨系统调研链路，再补运行层、资产自动化、任务与质疑、治理。
