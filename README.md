# port-ev-fleet-scheduler

**港区电动集卡任务派发与协同充电调度系统。** 它在同一个决策周期里安排“哪辆车做哪项任务”和“哪辆车何时在哪个充电位补电”，在电量不低于安全余量的前提下，减少任务逾期、充电排队和单位任务能耗。

问题规模是一个码头的单个班次：10 辆电动集卡、3 个充电位、40 项运输任务、8 小时。自带的 30 个合成场景上，先到先服务的固定基线准时率为 80.00%，压力场景只有 49.00%；移植自原型、向前看 20 分钟的滚动启发式把准时率提到 90.17%（压力场景 80.75%），平均逾期从 5.611 分钟降到 2.194 分钟，单任务能耗从 14.169 降到 12.386 千瓦时。本系统要在同一批场景上验证更好的派单与充电策略。

面向港口的班次调度与运营人员，以及想做调度算法对比的开发者和研究者。

## 第六阶段入口

主站保留[调度台](http://127.0.0.1:8080/)、[回放台](http://127.0.0.1:8080/replay)、[充电配置](http://127.0.0.1:8080/charging)和[评估实验室](http://127.0.0.1:8080/evaluation)。调度台默认空选，先创建或选择模拟运行。评估完成后可下载原四种格式、中文汇总 CSV 和离线 PDF。

- [工程总览](http://127.0.0.1:8080/overview)提供 30 组存档、负荷筛选和反例。高峰组准时率下降 1.50 个百分点，可按相同种子重算。
- [双算法对比](http://127.0.0.1:8080/compare)从开班比较两种策略，或在扰动生效后分叉。实验仿真在独立进程完成，不写入调度历史。
- [指挥中心](http://127.0.0.1:8080/command/)支持双屏、跟车、首次分歧与重排审计。[比赛演示](http://127.0.0.1:8080/compare?show=1)预置 S006 急单与 C03 停运。
- **实际节费实验结论**已由项目负责人确认。对应电费、综合成本金额和比例待同步。页面的调参测算、年度外推及旧批次能耗降幅分别列示。真人评审 KPI-08 仍为 `PENDING_HUMAN_TRIAL`。

只做现场演示时，在仓库根目录执行 `bash infra/scripts/demo.sh 8081`，打开 [8081 指挥中心](http://127.0.0.1:8081/command/)。也可执行 `bash infra/scripts/demo.sh 8082` 打开 [8082 比赛演示](http://127.0.0.1:8082/compare?show=1)。两站可独立启动，原四页的操作写到各自的演示库。参阅[启动、离线交付、实验口径与回退](docs/guides/comparison-and-demo.md)。

## 功能特性

| 能力                   | 说明                                                                                                                                                                                                                                                                                                                                    | 状态 |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- |
| 工程骨架与工具链       | Python 与前端双 workspace、提交钩子、持续集成                                                                                                                                                                                                                                                                                           | 可用 |
| 数据契约               | 事件目录 v1 与领域数据的 JSON Schema，生成 Python 模型与 TypeScript 类型，改动后未重新生成会被拦下                                                                                                                                                                                                                                      | 可用 |
| 数据库表与迁移         | 32 张表：主数据、运行态、决策与审计、配置、异步作业与评估；约束与触发器齐全，空库可升级可回滚                                                                                                                                                                                                                                           | 可用 |
| 场景数据集入库         | 读取数据集的 11 个 CSV，校验主外键、时间窗、路网连通性、结果与主数据是否一致后写入库，带包哈希，可逐字段核对                                                                                                                                                                                                                            | 可用 |
| 容器化启动             | 一条命令启动 PostgreSQL 17、API 与 nginx，含 WebSocket 代理                                                                                                                                                                                                                                                                             | 可用 |
| API 健康检查           | 存活与就绪端点                                                                                                                                                                                                                                                                                                                          | 可用 |
| API 会话与防护         | 统一的错误结构；会话 Cookie 与 CSRF 令牌；主机名、来源与请求体大小的检查；交互文档                                                                                                                                                                                                                                                      | 可用 |
| 命令通道               | 向运行发送命令：命令号幂等、版本检查、发件箱投递、失败重试与三种终态；`disturbance.inject`、`observation.ingest`（带 `(run_id, source, event_id)` 去重与 `observation_receipt` 台账）与 `run.cancel` 已接入作业调度与 Worker 执行                                                                                                       | 可用 |
| 仿真 Worker 与事件链路 | 异步建运行/推进/快照/重试与能力端点；独立 Worker 子进程池（spawn、心跳、卡死强杀、空闲回收）；`LISTEN/NOTIFY` 加周期补读 WebSocket Hub（支持 `events-v1` 子协议协商）、每客户端有界队列与慢客户端断连（1008）、事件与快照回放端点                                                                                                       | 可用 |
| 前端应用壳与世界状态   | React 19 应用壳（布局、路由、错误边界、OpenAPI 客户端、会话状态、开发代理）；独立外部 `WorldStore`、33 类事件纯函数 `apply`、0.25s 播放缓冲、10 Hz 节流 `useSyncExternalStore` 与 `/ws` 先订阅后补读、按 `seq` 幂等去重与指数退避续传客户端                                                                                             | 可用 |
| 领域内核               | 实体、六种度量的单位类型、不变量，以及能量模型（任务与空驶能耗、SOC 折算、线性充电、出发与完成时刻）；纯 Python，持续集成强制它不做 I/O、不依赖任何包                                                                                                                                                                                   | 可用 |
| 仿真内核               | 离散事件仿真：事件堆、仿真时钟、决策点识别、推进到下一决策点或指定时刻，事件带序号发出；随机按名字分成互不相干的流，同种子两次运行的事件逐条相同；运行状态可存为 JSON 并从存档接着跑。纯 Python，持续集成强制它不做 I/O、不依赖领域内核以外的任何包                                                                                     | 可用 |
| 状态机                 | 车辆、任务与充电位怎样随事件变化：三张迁移表管着“从哪个状态来、到哪个状态去”，非法迁移被拒绝且实体不变；电量按千瓦时记账，任何派单都不会让电量低于余量；充电位预约，排到队尾或最早的空档；充电位停运时截断正在进行的充电、取消还没开始的、收回受影响的任务并重新释放。在 30 个数据集场景上以随机策略加随机停运验证。同样是纯 Python     | 可用 |
| 固定基线策略           | `fcfs_baseline`：开局按任务的释放顺序排定整班的计划，每项任务交给完成最早的那辆车（并列时先看充电等待，再看车号），电量不高于充电阈值时先经充电位再去做。30 个场景的逐任务结果与数据集的参考结果逐格一致，是其他策略的对比基准。策略按名字登记，供仿真 Worker 按名启动；同样是纯 Python                                                 | 可用 |
| 滚动启发式             | `rolling_heuristic`：向前看 20 分钟，每一步在“任务、车辆、直去或先去哪个充电位”的全部做法里取打分最低的一个派出去；打分看晚几分钟（按任务优先级加权）、充电等待、能耗和完成时刻。移植自原型，在 30 个场景上的准时率 90.17%、平均逾期 2.194 分钟、单任务能耗 12.386 千瓦时，与原型一致；每次派单留下一句理由和被排除的候选。纯 Python    | 可用 |
| KPI 计算               | 从一次运行的事件读出逐任务结果和充电会话，算出 KPI 契约的全部指标：完成与准时、平均逾期与 90 分位、充电次数与排队、能耗与单任务能耗、余量违规、未分配，以及电费、充电功率峰值、车辆利用率、重排时延、数据质量处理率。固定基线在 30 个场景上的汇总与逐任务结果同数据集的参考结果逐格一致；结果先按契约校验，再写入两张 KPI 表。纯 Python | 可用 |
| 自动化测试             | 一条命令跑完全部测试：临时数据库、Hypothesis 不变量测试（含领域内核与数据库约束的对照）、浏览器端到端冒烟，以及 Python 与前端的覆盖率门槛                                                                                                                                                                                               | 可用 |
| 业务页面               | 调度台（运行控制、2D/3D 态势、KPI 事件溯源、基线对比、决策理由、资源甘特、扰动注入、计划审批确认流与审计轨迹）、回放台、充电配置（资源管理、不可变版本、CSV 导入导出、分时电价编辑器、权重预设与在线试算）与评估实验室（多场景/多策略租约评估、配对差值与多格式导出）全部可用                                                           | 可用 |
| 联合调度               | `joint_rolling` 在同一周期结合充电插件回退链与硬约束预演完成派单与充电协同，0 余量违规，决策 P95 约 386 ms                                                                                                                                                                                                                              | 可用 |
| 约束规划与强化学习     | `cpsat_rolling`（30 场景总准时率 91.33%、压力场景 83.00%、决策 P95 约 51–55 ms，超时/校验不过自动回退）与 `rl_policy`（Gymnasium 环境、MAPPO 确定性训练、`rl_model` 登记、决策 P95 约 5.5 ms `< 20 ms`、0 余量违规）均已交付                                                                                                            | 可用 |
| 批量评估与验收         | 30 个场景、多策略与多种子并行批跑，支持数据库租约接管、按负荷分组、配对比较（含 P90 与不利差值保留）、CSV/JSON/Markdown 输出及三重指纹；内置全目标 KPI 自动化验收运行器（30 场景 × 5 策略、120 单扰动、复合扰动、480 数据质量与 10 种子 RL 重复性）与性能/非阻塞并发/长时内存压测套件                                                   | 可用 |
| 决策可解释             | 调度台实时展示每次派单与充电决策的选择理由、排除候选及输入指纹，并支持按车号/任务筛选                                                                                                                                                                                                                                                   | 可用 |
| 可复现                 | 场景、策略、求解器种子分别记录，同种子结果逐条相同；支持三重指纹（代码/数据包/依赖锁）与 10 种子随机策略重复性验收报告                                                                                                                                                                                                                  | 可用 |
| 实时三维监控与回放     | 路网、集卡、充电位的三维场景，可拖动到任意时刻；现已交付 12 节点 / 17 边路网与 3 充电站三维骨架、集卡空驶/载货/充电/隔离/延迟 3D 模型、零重渲染路径插值及单 Draw-Call 图集 SOC 标牌（60 倍速 `60.20–60.53 FPS`、0 次 >50 ms 长任务），以及含运行选择、`TimeBar`、事件账本与 ECharts 车辆/充电桩检视抽屉的回放台（<1s 拖动）             | 可用 |
| 扰动与数据质量         | 充电位停运、任务波峰、道路变慢、车辆延迟；缺失/异常 SOC 隔离与恢复、过时遥测/充电位丢弃、重复任务去重；经命令与回执台账注入并在快照续算时锁定已承诺动作；120 个单扰动与 480 个质量用例全部通过校验                                                                                                                                      | 可用 |
| 生产加固与离线交付     | 只读根文件系统、非 root、资源与日志限额的生产 Compose 档（命名卷）；镜像与依赖离线打包、SHA-256 校验与断网加载脚本；PostgreSQL 二进制备份、校验与无损恢复脚本                                                                                                                                                                           | 可用 |

## 快速开始

### 前置条件

| 工具                                                                         | 版本    | 用途                                       |
| ---------------------------------------------------------------------------- | ------- | ------------------------------------------ |
| [uv](https://docs.astral.sh/uv/)                                             | 0.11.7  | 下载 Python 3.12 并安装 Python 依赖        |
| [pnpm](https://pnpm.io/)                                                     | 11.13.0 | 安装前端依赖、运行前端脚本                 |
| [Node.js](https://nodejs.org/)                                               | 26.15.0 | 由 `.nvmrc` 固定                           |
| [fnm](https://github.com/Schniz/fnm) 或 [nvm](https://github.com/nvm-sh/nvm) | 任意    | 把 Node 切到上面固定的版本；已激活时可省略 |
| Git                                                                          | 任意    | 获取代码、安装提交钩子                     |
| [Docker Desktop](https://www.docker.com/products/docker-desktop/)            | 29.7    | 运行 PostgreSQL 17 与容器栈                |

Python 不需要预先安装。Windows 上请用 Git Bash 执行下面的命令。

### 安装

```bash
git clone https://github.com/babybitter/port-ev-fleet-scheduler.git
cd port-ev-fleet-scheduler
bash infra/scripts/bootstrap.sh
```

预期输出的末尾：

```
[bootstrap] node 26.15.0 via fnm
[bootstrap] uv 0.11.7
[bootstrap] pnpm 11.13.0
[bootstrap] python 3.12.13
[bootstrap] frontend dependencies installed
[bootstrap] browser for the end-to-end tests installed
[bootstrap] git hooks installed
[bootstrap] done. Common commands: ...
```

第一条行尾的后缀取决于切换方式（`via fnm`、`via nvm`，Node 已是固定版本时没有后缀）。首次运行需要联网下载全部依赖，其中包括 CPU 版 PyTorch，以及端到端测试用的浏览器（Windows 上约 440 MiB）。依赖、缓存和浏览器默认落在系统盘；要放到别的盘，先按“配置说明”里的“缓存、包安装与数据的目录”设好环境变量，再运行引导脚本。

### 启动容器栈

```bash
bash infra/scripts/up.sh
```

预期输出的末尾：

```
[up] the stack is healthy
[up] page        http://127.0.0.1:8080
[up] API health  http://127.0.0.1:8080/api/health
[up] check       bash infra/scripts/smoke.sh
[up] logs        bash infra/scripts/logs.sh
[up] stop        bash infra/scripts/down.sh
```

首次运行会构建三个镜像。独立实验服务使用 API 镜像，四个容器分别运行数据库、业务 API、实验服务和网页代理。构建需要几分钟，之后只重建有改动的部分。`bash infra/scripts/down.sh` 停止并移除容器，默认保留数据库的数据卷。

镜像、容器和数据卷里的数据不在仓库目录下，而在 Docker Desktop 的数据盘里：一个 `docker_data.vhdx` 文件，位置由 Docker Desktop 设置里的 Disk image location 决定。换盘用这一项设置来迁，不要手工移动那个文件。数据库的内容都在命名卷 `port-ev-fleet-scheduler_pgdata` 里，跟着数据盘走。本机把这个目录放在 `E:\DockerDesktopWSL`。

## 最小可用示例

系统提供环境自检、契约校验、开发与生产加固容器栈、会话与错误结构、数据库迁移与数据导入、领域与仿真内核、五档调度策略阶梯、外挂充电优化插件（含可运行示例）、KPI 计算与批量/全目标验收评估、异步作业/事件/WebSocket 链路，以及调度台、回放台、充电配置与评估实验室四大业务页面。

**1. 运行测试，确认依赖完整：**

```bash
uv run pytest
```

```
====================== 1626 passed, 490 skipped in 72.30s ======================
```

其中含契约测试（24 份 Schema 与 55 份生成产物核对，数据集 11 个文件的列名与契约字段逐一对应，8,640 行全部通过校验）；以及领域内核、仿真内核、五档策略阶梯、充电插件与规模基准、强化学习环境与 MAPPO、KPI、批量评估、全目标验收/性能压测/运维部署测试、持久化、Worker、API、WebSocket 实时事件流与回放、不变量与数据库端到端测试。第 3 步启动容器栈之后，不设 `PORTEV_STACK_URL` 运行 `uv run pytest --cov` 可同时覆盖依赖数据库与容器栈的测试。

要连数据库与容器栈一起、一次跑完，只需要一条命令：

```bash
pnpm test:all
```

全栈测试会迁移数据库并写入测试记录。请在独立项目和专用卷上执行。测试脚本在场景表为空时导入标准场景，已有场景不会被替换。服务启动、版本核对与停止方法见[演示指南](docs/guides/comparison-and-demo.md)。

它先按当前代码构建镜像并启动容器栈（API 存活检查不依赖表已迁移，空卷亦可健康启动），把容器栈自己的数据库迁移到最新版本（已经迁移过的不会有变化），然后在栈上跑三样：Python 的全部测试（含冒烟测试和需要数据库的不变量测试，临时数据库建在容器栈的 PostgreSQL 上）、前端的单元测试、前端的端到端测试（在 Playwright 自带的 Chromium 里打开页面，经 nginx 访问 API）。前两样各带覆盖率门槛：Python 的分支覆盖不低于 95%，前端的语句、函数、行不低于 90%、分支不低于 85%，不到门槛就失败。任何一样失败就停。整条命令在 CI 上通常十余分钟，前端镜像需要重建时再多一分钟。前提是 Docker Desktop 在运行，并且端到端测试的浏览器已经下载，`bash infra/scripts/bootstrap.sh` 会做这件事。

**2. 检查生成的代码与契约一致：**

```bash
uv run python contracts/generate.py --check
```

```
contracts: 55 generated files are up to date.
```

契约是 `contracts/` 下的二十四份 JSON Schema 和一份事件目录，覆盖场景输入、配置版本、KPI、充电问题与充电计划、运行与作业控制、Worker 协议与快照、WebSocket 订阅请求与推送帧、错误、会话、命令，以及 33 种事件。Python 模型和 TypeScript 类型都由它们生成，两边共用同一批样例做校验。做法见[契约说明](contracts/README.md)。

**3. 启动容器栈，迁移开发数据库：**

```bash
bash infra/scripts/up.sh && uv run python -m portev.persistence upgrade
```

```
[migrate] portev is at 0007
```

API 启动时不迁移数据库，全新的容器栈起来后库是空的，所以迁移要先做一次，再做下一步的自检。数据库无论处在哪个版本，这条命令都把它带到最新版本，重复执行没有副作用；此后库里有 32 张表（11 张主数据表、9 张运行态表、6 张决策与审计表、6 张配置与评估模型表）。事件表只追加，配置版本不可修改，同一充电桩的活动预约时段不重叠，这些规则由数据库自己把关。`uv run python -m portev.persistence current` 打印当前版本，`downgrade base` 撤销全部迁移并删掉这些表。

**4. 自检：**

```bash
bash infra/scripts/smoke.sh
```

```
============================= 16 passed in 1.08s ==============================
```

这 16 项检查都经 nginx 访问：页面、它引用的脚本与图标、`/api/health`、`/api/ready`、交互文档与 OpenAPI 文档、找不到的路由、打开与结束会话、发送命令、被拒绝的主机名、本机设有代理时仍然直达容器栈，以及 WebSocket 握手与它被拒绝的情形。浏览器打开 <http://127.0.0.1:8080> 看到的是前端应用壳：左边的菜单通向七个页面，右上角是会话状态；`/api/health` 返回 `{"status":"ok"}`，`/api/ready` 返回 `{"status":"ready","checks":{"database":"ok"}}`；交互文档在 <http://127.0.0.1:8080/api/docs>。

**5. 打开一个会话，再看一个错误：**

```bash
curl -s -X POST http://127.0.0.1:8080/api/v1/session
curl -s -X DELETE http://127.0.0.1:8080/api/v1/session
```

```
{"role":"operator","csrf_token":"2mA5VJq0bKf8yLx1RdT9wNc4sHp7eZgU","expires_in_s":86400}
{"error":{"code":"session_required","message":"A request that changes something needs a session. Open one with POST /api/v1/session.","request_id":"ad609e2c6b7a7bc1"}}
```

会话是一个只有浏览器能读的 Cookie，写请求（POST、PUT、PATCH、DELETE）还要带上打开会话时返回的 `csrf_token`，放在 `X-CSRF-Token` 头里。API 回答的每一个错误都是同一种结构：`code` 给程序判断，`message` 给人看，`request_id` 用来在日志里找到这一次请求。

**6. 导入场景数据集：**

```bash
uv run python -m portev.persistence import && uv run python -m portev.persistence verify --sample 100
```

```
[import] 8,640 rows written: 30 scenarios, 11 tables, 30 reference runs, 90 charging stations derived
[verify] 100 of 8,640 rows compared, evenly spread over the tables, and 30 reference runs and 90 charging stations: all match the database
```

数据集在 `docs/数据集`，共 11 个 CSV、8,640 行。其中 9 个文件是主数据（7,410 行），两个是固定基线跑出来的参考结果（1,230 行）。导入之前逐项校验：主键与引用、时间窗、路网连通性、车辆电量范围、充电位数量、参考结果与主数据是否对得上，以及与 `manifest.json` 的各项计数；有任何问题就一行都不写，并报出是哪一行。

参考结果挂在该场景的一条参考运行上，编号是 `场景号-BASELINE`，例如 `S001-BASELINE`：每个场景一条运行、一行整班的 KPI、40 行逐任务结果。它是“只有结果、没有过程”的运行，不带事件和状态，以后评估时拿新策略的运行与它对比。库里 30 个场景的基线准时率平均为 80.00%，其中压力场景为 49.00%。

`verify` 把库里的数据与 CSV 逐字段比较，去掉 `--sample 100` 则比较全部行。重复导入是安全的：包里点名的场景名下的数据被整体替换，其他场景不动。

**7. 启动前端开发服务器：**

```bash
pnpm dev
```

```
  VITE v8.4.2  ready in 246 ms

  ➜  Local:   http://localhost:5173/
```

用浏览器打开 <http://localhost:5173>：左边是菜单，通向调度台、回放台、充电配置、评估实验室四个完整业务页面（地址不存在时展示 404 返回引导页）；右上角是页面与 API 的会话状态。开发服务器把 `/api` 与 `/ws` 转给 API（目标由 `API_URL` 指定，见配置说明），API 跑在宿主机上时，先在另一个终端里启动它：

```bash
uv run uvicorn portev.api.app:create_app --factory --reload
# 另开终端启动只读实验服务
uv run uvicorn portev.api.lab:app --host 127.0.0.1 --port 8001
```

API 在运行时右上角是“操作员会话”，调度操作、扰动注入、配置保存与评估发起均可正常提交。API 没有启动时页面照常可看，右上角写“连不上 API：页面可以看，改动无法提交。”，并给出“重试”按钮。按 `Ctrl+C` 停止。前端自己的单元测试是 `pnpm test`；在浏览器里打开页面、对着容器栈跑的端到端测试是 `pnpm test:e2e`。

容器栈里的页面（<http://127.0.0.1:8080>）是同一套前端的生产构建，由它自己的 nginx 转给容器里的 API，不需要再启动什么。

**8. 运行批量评估、KPI 门禁与示例充电插件：**

```bash
uv run python -m portev.batch_eval.gate --workers 2
uv run pytest examples/charging_plugin/tests -v
```

`portev.batch_eval.gate` 在 30 个标准场景上核对零余量违规、固定基线/滚动启发式 KPI 与重排时延 P95 门槛；`examples/charging_plugin` 演示如何编写外挂充电优化算法并通过官方 `assert_optimizer_conformance` 一致性套件，完整步骤见[充电优化插件开发指南](docs/guides/charging-plugin-guide.md)。

## 配置说明

| 项                                         | 位置                               | 默认值                   | 说明                                                                                             |
| ------------------------------------------ | ---------------------------------- | ------------------------ | ------------------------------------------------------------------------------------------------ |
| `API_URL`                                  | 环境变量                           | `http://127.0.0.1:8000`  | `pnpm dev` 时 `/api` 与 `/ws` 的代理目标                                                         |
| `PORTEV_DATABASE_URL`                      | 环境变量，可选                     | 本机容器栈的 `portev` 库 | 数据库的 SQLAlchemy 地址，API 与迁移命令共用；容器栈里的 API 容器指向 `db` 主机                  |
| `PORTEV_TEST_DATABASE_URL`                 | 环境变量，可选                     | 本机容器栈的 `portev` 库 | 测试在这台服务器上新建临时库，用完删除；连不上时，设置了就失败，没设置就跳过                     |
| `PORTEV_STACK_URL`                         | 环境变量，可选                     | 未设置                   | 容器栈的地址；设置后，经 HTTP 访问容器栈的测试（冒烟与端到端）才会运行，`pnpm test:all` 自动设置 |
| `PORTEV_HYPOTHESIS_PROFILE`                | 环境变量，可选                     | `portev`                 | 不变量测试的搜索密度：`portev` 每项 100 个例子，`thorough` 每项 2,000 个                         |
| Node 版本                                  | `.nvmrc`                           | `26.15.0`                | 首次安装时校验，见常见问题                                                                       |
| Python 版本                                | `.python-version`                  | `3.12`                   | uv 据此下载解释器                                                                                |
| pnpm 版本                                  | `package.json` 的 `packageManager` | `11.13.0`                |                                                                                                  |
| `UV_CACHE_DIR`、`UV_PYTHON_INSTALL_DIR` 等 | 环境变量，可选                     | 各工具的默认位置         | uv 的缓存与解释器目录；其余工具的同类变量见下面“缓存、包安装与数据的目录”                        |
| `FNM_DIR`                                  | 环境变量，可选                     | fnm 的默认位置           | fnm 不在 `PATH` 上时，引导脚本到这里查找                                                         |

API 的设置都是 `PORTEV_` 开头的环境变量，也可以写在 API 工作目录下的 `.env` 文件里。留空的变量等于没设置：

| 变量                                  | 默认值                  | 说明                                                                      |
| ------------------------------------- | ----------------------- | ------------------------------------------------------------------------- |
| `PORTEV_ALLOWED_HOSTS`                | `127.0.0.1, localhost`  | API 应答的主机名，逗号分隔；别的名字要经过设了密钥的代理                  |
| `PORTEV_PROXY_KEY`                    | 未设置                  | 设置后，每个请求都要在 `X-PORTEV-Proxy` 头里带上它，由 nginx 添加         |
| `PORTEV_ALLOWED_ORIGINS`              | 空                      | 除 API 自己的来源之外，允许发起写请求的来源，逗号分隔                     |
| `PORTEV_MAX_BODY_BYTES`               | `65536`                 | 请求体上限，超过即拒绝                                                    |
| `PORTEV_SESSION_TTL_S`                | `86400`                 | 会话时长，单位秒                                                          |
| `PORTEV_MAX_SESSIONS`                 | `1000`                  | 同时有效的会话数上限                                                      |
| `PORTEV_SECURE_COOKIES`               | `false`                 | 会话 Cookie 只经 HTTPS 发送；API 在 TLS 代理之后时设为 `true`             |
| `PORTEV_ADMIN_CODE`                   | 未设置                  | 场景管理员口令；未设置时 API 生成一个，保存在仓库之外的状态目录           |
| `PORTEV_STATE_DIR`                    | `~/.local/state/portev` | API 为自己保存文件的目录，目前只有管理员口令                              |
| `PORTEV_MAX_WORKERS`                  | `4`                     | 同时保留和调度的仿真 Worker 子进程数量上限                                |
| `PORTEV_WORKER_IDLE_TTL_S`            | `300.0`                 | 持有暂停运行的空闲 Worker 在回收前保留的秒数                              |
| `PORTEV_WORKER_FIRST_REPLY_TIMEOUT_S` | `60.0`                  | 新启动 Worker 子进程发出首条消息前的等待上限（秒）                        |
| `PORTEV_WORKER_HEARTBEAT_TIMEOUT_S`   | `15.0`                  | 存活 Worker 无心跳或应答超过该秒数时判定卡死并强杀                        |
| `PORTEV_DEFAULT_JOB_TIME_LIMIT_S`     | `300.0`                 | 未指定 `time_limit_s` 时 `run.advance` 作业的默认耗时上限（秒）           |
| `PORTEV_JOB_POLL_INTERVAL_S`          | `0.25`                  | 作业队列无唤醒信号时的最大轮询等待间隔（秒）                              |
| `PORTEV_WS_CLIENT_QUEUE_SIZE`         | `2000`                  | 每个 WebSocket 客户端的有界推送帧队列容量；溢出即以 `1008` 断开该慢客户端 |
| `PORTEV_WS_POLL_INTERVAL_S`           | `1.0`                   | WebSocket Hub 未收到 `pg_notify` 时的兜底轮询补读间隔（秒）               |
| `PORTEV_WS_BATCH_LIMIT`               | `200`                   | 单个 `events` WebSocket 推送帧最多携带的事件条数                          |
| `PORTEV_CHARGING_ALGORITHM`           | `auto`                  | API 默认选用的充电优化插件名称                                            |
| `PORTEV_CHARGING_SYNC_LIMIT_MS`       | `5000`                  | `/api/v1/charging/optimize` 自动转 `202` 异步作业的时限阈值（毫秒）       |
| `PORTEV_CHARGING_ASYNC_WORKERS`       | `2`                     | 异步充电优化线程池工作线程数量上限                                        |
| `PORTEV_EVAL_MAX_WORKERS`             | `2`                     | 异步批量评估（`/api/v1/evaluations`）后台并发作业线程数上限               |

容器栈的设置写在仓库根目录的 `.env` 里，模板是 [`.env.example`](.env.example)：

| 变量                                                     | 默认值                        | 说明                                                                                                       |
| -------------------------------------------------------- | ----------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `PORTEV_HTTP_BIND`                                       | `127.0.0.1`                   | nginx 绑定的地址；只让本机访问                                                                             |
| `PORTEV_HTTP_PORT`                                       | `8080`                        | 页面、`/api`、`/lab/`、`/ws` 的宿主端口                                                                    |
| `PORTEV_ALLOWED_HOSTS`、`PORTEV_PROXY_KEY`               | API 的默认值                  | 让别的机器访问时设置，两个都要设；见[决策记录 0013](docs/adr/0013-api-assembly-errors-session-and-csrf.md) |
| `PORTEV_ADMIN_CODE`、`PORTEV_SECURE_COOKIES`             | API 的默认值                  | 交给 API 容器                                                                                              |
| `PORTEV_DB_PORT`                                         | `5432`                        | PostgreSQL 的宿主端口                                                                                      |
| `PORTEV_DB_NAME`、`PORTEV_DB_USER`、`PORTEV_DB_PASSWORD` | `portev`                      | 开发数据库的库名与凭据                                                                                     |
| `PORTEV_PYPI_INDEX_URL`                                  | `https://pypi.org/simple`     | 构建 API 镜像用的包索引                                                                                    |
| `PORTEV_NPM_REGISTRY`                                    | `https://registry.npmjs.org/` | 构建前端镜像用的 npm 源                                                                                    |

**缓存、包安装与数据的目录**

工具链默认把缓存、解释器、浏览器和全局包都放在系统盘，Docker Desktop 的数据盘默认也在系统盘。它们的位置由下表决定，都可以改到非系统盘；项目本身不依赖任何盘符。本机的约定是全部放在 E 盘：已有的五个目录原样沿用，其余的统一放进 `E:\dev-packages\`，完整的规则与理由见[决策记录 0025](docs/adr/0025-e-drive-storage-for-caches-packages-and-docker.md)。

| 东西                           | 环境变量                                         | 本机约定目录                                               | 说明                                                          |
| ------------------------------ | ------------------------------------------------ | ---------------------------------------------------------- | ------------------------------------------------------------- |
| uv 的缓存                      | `UV_CACHE_DIR`                                   | `E:\uv-cache`                                              |                                                               |
| uv 下载的 Python 解释器        | `UV_PYTHON_INSTALL_DIR`                          | `E:\uv-python`                                             |                                                               |
| `uv tool install` 装的全局工具 | `UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`                 | `E:\dev-packages\uv-tools`                                 | 可执行文件在其下的 `bin`，需在 `PATH` 上                      |
| fnm 与它装的 Node              | `FNM_DIR`                                        | `E:\fnm`                                                   | fnm 不在 `PATH` 上时，引导脚本到这里找                        |
| pnpm 的包存储                  | `PNPM_CONFIG_STORE_DIR`                          | `E:\.pnpm-store`                                           | 不设时各项目各自记录，换项目会回到系统盘                      |
| pnpm 的元数据缓存与状态        | `PNPM_CONFIG_CACHE_DIR`、`PNPM_CONFIG_STATE_DIR` | `E:\dev-packages\pnpm-cache`、`E:\dev-packages\pnpm-state` |                                                               |
| pnpm 的全局包                  | `PNPM_HOME`                                      | `E:\dev-packages\pnpm-global`                              | 需在 `PATH` 上                                                |
| npm 的缓存                     | `npm_config_cache`                               | `E:\dev-packages\npm-cache`                                | 也可写在用户目录的 `.npmrc` 里（`cache=...`）                 |
| npm 的全局包                   | 无（安装时指定 `--prefix`）                      | `E:\dev-packages\npm-global`                               | 已有全局命令仍在系统盘；新装全局包优先用 `pnpm add -g`        |
| pip 的缓存                     | `PIP_CACHE_DIR`                                  | `E:\dev-packages\pip-cache`                                |                                                               |
| Playwright 的浏览器            | `PLAYWRIGHT_BROWSERS_PATH`                       | `E:\dev-packages\playwright`                               | 约 1 GB；端到端测试从这里找浏览器                             |
| pre-commit 的钩子环境          | `PRE_COMMIT_HOME`                                | `E:\dev-packages\pre-commit`                               | 换目录后第一次提交会重新安装钩子                              |
| pyright 的下载缓存             | `PYRIGHT_PYTHON_CACHE_DIR`                       | `E:\dev-packages\pyright-cache`                            | 平时用包内自带的程序，不落盘                                  |
| PyTorch 权重、HuggingFace 缓存 | `TORCH_HOME`、`HF_HOME`                          | `E:\dev-packages\torch`、`E:\dev-packages\huggingface`     | 用到预训练权重或第三方模型时会缓存在这里                      |
| API 自己保存的文件             | `PORTEV_STATE_DIR`                               | `E:\dev-packages\portev-state`                             | 只影响在宿主机上直接运行的 API；容器里的 API 用容器内默认位置 |
| Docker Desktop 的数据盘        | Docker Desktop 设置里的 Disk image location      | `E:\DockerDesktopWSL`                                      | 镜像、容器与数据卷                                            |

项目的虚拟环境（`.venv`）和前端依赖（`node_modules`）跟着仓库走。缓存与仓库在同一个盘时，uv 和 pnpm 用硬链接共享文件而不是复制，否则会多占一倍空间，所以仓库、缓存和包存储要放在同一个非系统盘上。以上都是用户级环境变量，改完后新开的终端才会生效。今后新增缓存、包安装目录或临时排查文件，也一律放在 E 盘的这些目录下，不放系统盘，也不放系统的临时目录。

常用命令：

| 命令                                                                                         | 作用                                                                                                                                     |
| -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `uv run pytest`                                                                              | 运行测试                                                                                                                                 |
| `uv run python -m portev.batch_eval --out reports`                                           | 批量评估多场景×多策略×多种子并生成 JSON/CSV/Markdown 报告（加 `--db` 启用租约作业）                                                      |
| `uv run python -m portev.batch_eval.gate`                                                    | 在 30 个场景上校验零余量违规、原型 KPI 对齐与重排时延 P95 门槛（用于 CI 卡点）                                                           |
| `uv run python -m portev.batch_eval.acceptance --out reports/acceptance --workers 4 --strict | 一键执行全目标 KPI 验收（30 场景×5 策略、120 单扰动、复合扰动、480 数据质量、10 种子 RL 重复性）并输出 JSON/CSV/MD 报告                  |
| `uv run python -m portev.batch_eval.performance --mode all --out reports/performance`        | 执行 120 单扰动重排时延、满载并发非阻塞、Worker 强杀恢复与可配置时长 API 内存稳定性压测（前端 3D 内存压测用 `node web/e2e/soak-3d.mjs`） |
| `uv run python -m portev.train --out var/rl_models`                                          | 在指定场景上训练 MAPPO 策略、输出权重与学习曲线，并可选用 `--register-db` 登记到 `rl_model` 表                                           |
| `uv run pytest libs/domain libs/sim`                                                         | 只运行领域内核与仿真内核的测试，不需要数据库                                                                                             |
| `pnpm test:all`                                                                              | 一条命令跑完全部测试：先按当前代码构建并启动容器栈，再依次运行 Python 测试、前端单元测试与端到端测试，各带覆盖率门槛                     |
| `uv run pytest --cov`                                                                        | Python 测试，带覆盖率门槛（门槛只在容器栈运行时才到得了）                                                                                |
| `uv run ruff check .`                                                                        | Python 静态检查                                                                                                                          |
| `uv run ruff format .`                                                                       | Python 格式化                                                                                                                            |
| `uv run pyright`                                                                             | Python 类型检查                                                                                                                          |
| `uv run python contracts/generate.py`                                                        | 从契约重新生成代码                                                                                                                       |
| `uv run python contracts/generate.py --check`                                                | 检查生成的代码与契约一致                                                                                                                 |
| `uv run python -m portev.persistence upgrade`                                                | 迁移开发数据库到最新版本                                                                                                                 |
| `uv run python -m portev.persistence current`                                                | 打印数据库所在的版本                                                                                                                     |
| `uv run python -m portev.persistence import`                                                 | 校验数据集并写入数据库                                                                                                                   |
| `uv run python -m portev.persistence verify`                                                 | 把库里的数据与数据集逐字段比较                                                                                                           |
| `uv run python -m portev.persistence downgrade base`                                         | 撤销全部迁移，删除全部表                                                                                                                 |
| `pnpm dev`                                                                                   | 前端开发服务器                                                                                                                           |
| `pnpm lint`、`pnpm typecheck`、`pnpm test`                                                   | ESLint、类型检查、单元测试                                                                                                               |
| `pnpm test:coverage`                                                                         | 前端单元测试，带覆盖率门槛                                                                                                               |
| `pnpm test:e2e`                                                                              | 前端端到端测试，对着运行中的容器栈；需要 Playwright 的浏览器                                                                             |
| `pnpm build`                                                                                 | 前端生产构建                                                                                                                             |
| `pnpm format`、`pnpm format:check`                                                           | Prettier 格式化与检查                                                                                                                    |
| `pnpm stack:up`                                                                              | 构建镜像并启动容器栈                                                                                                                     |
| `pnpm stack:smoke`                                                                           | 容器栈端到端自检                                                                                                                         |
| `pnpm stack:logs`                                                                            | 跟随容器栈日志                                                                                                                           |
| `pnpm stack:down`                                                                            | 停止并移除容器                                                                                                                           |
| `bash infra/scripts/prod-up.sh`                                                              | 以生产加固档（只读根文件系统、非 root、资源与日志限额、命名卷）启动容器栈并幂等迁移                                                      |
| `bash infra/scripts/backup-db.sh [file.dump]`                                                | 对命名卷中的 PostgreSQL 执行自定义格式二进制备份并生成 `.sha256` 校验和                                                                  |
| `bash infra/scripts/restore-db.sh <file.dump> [db]`                                          | 校验 `.sha256` 后恢复到目标库（默认开发库，可指定独立恢复库）                                                                            |
| `bash infra/scripts/offline-pack.sh [dist/offline-bundle]`                                   | 导出 4 份容器镜像、预构建前端与 Compose/脚本的离线交付包与 SHA-256 清单（配合 `offline-verify.sh` / `offline-load.sh` 校验加载）         |
| `uv run pytest examples/charging_plugin/tests -v`                                            | 运行可运行示例充电插件（`example_edf`）的官方一致性测试与 entry points 发现测试                                                          |

## 项目结构

| 目录                 | 内容                                                                                                     |
| -------------------- | -------------------------------------------------------------------------------------------------------- |
| `apps/`              | 可执行入口：`api`、`worker`、`train`、`batch-eval`                                                       |
| `libs/`              | 库：`domain`、`sim`、`dispatch`、`charging`、`rl`、`eval`、`persistence`、`contracts`                    |
| `web/`               | React 前端：`src/app/` 应用壳，`src/pages/` 各页面，`src/shared/` API 客户端与通用件，`e2e/` 端到端测试  |
| `contracts/`         | 数据契约：`schemas/` 下的 JSON Schema、`examples/` 样例、`events/` 事件目录、`openapi/` 快照、生成脚本   |
| `infra/`             | 容器栈：`compose.yaml`、`docker/` 三个 Dockerfile、`nginx/` 代理配置、`postgres/` 初始化脚本、`scripts/` |
| `tests/`             | 跨模块的契约测试、数据库测试、不变量测试与容器栈冒烟；仓库根的 `conftest.py` 是全部测试共用的夹具        |
| `docs/`              | 原始方案、调研与基线、数据集；`docs/adr/` 是决策记录，`docs/guides/` 是交付工程与运维指南                |
| `examples/`          | 可运行扩展示例：`examples/charging_plugin/` 演示第三方充电优化插件与官方一致性测试                       |
| `.github/workflows/` | 两条持续集成流水线：`python` 与 `web`                                                                    |

`apps/` 与 `libs/` 下的主要模块已按依赖分层落地：`apps/api` 已有应用工厂、健康与就绪端点、会话与 CSRF 防护、统一错误、异步运行/作业/回放与能力路由、充电插件管理与优化/校验 REST 接口（`/api/v1/charging/*`，含超阈值 `202` 异步作业模式）、命令路由、Worker 进程池与监管、后台作业调度与 `disturbance.inject`/`observation.ingest`/`run.cancel` 命令处理器，以及 `LISTEN/NOTIFY` WebSocket 事件推送；`apps/worker` 已有独立于数据库和 API 的仿真子进程入口、JSON 行协议、状态投影和会话封装；`apps/batch-eval` 已有 `python -m portev.batch_eval` 多进程批量评估 CLI、配对/分组报告导出、`python -m portev.batch_eval.gate` CI KPI 回归门槛、`python -m portev.batch_eval.acceptance` 全目标 KPI 验收报告生成器及 `python -m portev.batch_eval.performance` 性能/并发/稳定性验证套件；`libs/contracts` 已有 24 份契约生成的数据模型，`libs/persistence` 已有 32 张表的模型、迁移（至 `0007`）、数据集导入、场景装配、运行与作业队列、整批原子落库、`observation_receipt` 台账与 `evaluation_job`/`evaluation_trial` 租约读写、事件与快照回放读函数和命令通道；`libs/domain` 已有场景、任务、车辆、充电位与路网的实体，带单位的度量，在构造时检查的不变量，以及能量模型；`libs/sim` 已有仿真内核，以及车辆、任务与充电位的状态机与扰动/数据质量处置；`libs/charging` 已有充电优化协议（`ChargingOptimizer`、`ProblemSource`、`PlanSink`）、插件注册表与时间片回退链、独立硬约束校验器、一致性测试套件、多档规模基准、`heuristic`/`milp_pulp`/`cpsat` 三款内置插件，以及按需注册的 `joint_rolling` 与 `cpsat_rolling` 联合调度策略；`libs/rl` 与 `apps/train` 已有 Gymnasium 离散事件环境封装（`PortEvFleetEnv`）、共享 MLP+Transformer MAPPO 训练器、确定性 checkpoint 存取、`python -m portev.train` 训练入口与 `rl_policy` 推理策略；`libs/dispatch` 已有固定基线策略、滚动启发式和按名字找策略的登记表；`libs/eval` 已有从一次运行的事件算出 KPI 的计算，并与 `libs/persistence` 的入库函数衔接。`web` 已有应用壳（布局与菜单、七个页面的入口、404 页、错误边界、按 OpenAPI 文档定类型的 API 客户端）、`WorldStore` 实时状态归并器、`/ws`（`events-v1`）客户端，以及按需懒加载的 `scene3d` 三维港区与集卡实时动画视图（调度台首页已挂载）。Python 包统一以 `portev.<名称>` 导入，例如 `portev.domain`。

## 常见问题

**`pnpm install` 提示 `Node 26.15.0 is required (see .nvmrc)`**
当前终端的 Node 不是固定版本。安装 fnm 或 nvm 后重新运行 `bash infra/scripts/bootstrap.sh`，它会自动切换。这个校验只在首次安装时执行。引导脚本只在自己运行的那一次里切换，不改你的终端；之后在新终端里跑 `pnpm dev`、`pnpm build` 之前，先切到固定版本（fnm 是先 `eval "$(fnm env --shell bash)"` 再 `fnm use`，nvm 是 `nvm use`），否则用的还是系统装的 Node。

**Windows 上提示找不到 `bash`**
引导脚本需要 Bash，请用 Git Bash 执行。

**提交时提示 `prettier reformatted N file(s)` 或 `files were modified by this hook`**
提交钩子自动格式化了文件，并中止了这次提交。检查改动，重新 `git add` 这些文件后再提交。

**提交时提示 `The frontend toolchain is not installed`**
运行 `bash infra/scripts/bootstrap.sh`。

**提交时提示 `Generated files do not match contracts/`**
改动了一份契约、API 路由或生成器的版本，却没有重新生成。运行 `uv run python contracts/generate.py`，把列出的文件一起 `git add` 后再提交。

**`docker compose build` 报 `x-docker-expose-session-sharedkey ... non-printable ASCII characters`**
仓库所在目录的名称含有中文等非 ASCII 字符，Compose 自带的构建器在这种路径下不可用。改用 `bash infra/scripts/up.sh`，它逐个构建镜像，不受目录名影响。

**启动容器栈时提示端口被占用**
在 `.env` 里修改 `PORTEV_HTTP_PORT` 或 `PORTEV_DB_PORT`，模板见 `.env.example`。

**Docker Desktop 重启之后容器是 `Exited (255)`，或者 `docker info` 没有回应**
Docker Desktop 没在运行，或者刚重启过。先启动它，等 `docker info` 有回应，再 `bash infra/scripts/up.sh`，数据卷里的数据库不受影响。迁移过数据盘的，顺便确认设置里的 Disk image location 指向新的位置，`wsl -l -v` 里 `docker-desktop` 是 Running。

**`docker compose ps` 的 IMAGE 一栏显示一串散列**
清理过镜像时，还在运行的容器可能指向已经没有标签的旧镜像，容器本身照常工作。下一次 `bash infra/scripts/up.sh` 会重新构建并创建容器，之后恢复显示镜像名。

**未启动容器栈时 `uv run pytest` 有较多测试显示 skipped**
跳过的是依赖 PostgreSQL 的测试（数据库与约束验证、命令通道、运行/作业/批落库与真实进程和事件链路 API 联调、数据库不变量对照、模型登记）、16 项容器栈冒烟测试以及 1 项 Windows 上跳过的文件权限检查测试。先 `bash infra/scripts/up.sh`，再 `bash infra/scripts/smoke.sh`；在容器栈运行后通过 `pnpm test:all`（`bash infra/scripts/test.sh`）一次跑完全部验证，最终验收实测全仓 Python `2208 passed, 1 skipped`（分支覆盖率 `95.64%` ≥ `95%`）、前端单测 `22 files / 105 passed`（语句 `95.22%` / 分支 `85.08%` / 函数 `93.75%` / 行 `96.01%`）、Playwright 端到端 `19 passed (53.4s)`（覆盖调度台、回放台 `< 1s` 拖动、60 倍速整班 10 车三维回放 `60.20–60.53 FPS` 且 0 次 >50 ms 长任务、确认流/审批/审计、充电配置版本/CSV/电价/权重/在线试算与评估实验室），示例充电插件 `2 passed`，以及 CI KPI 回归门禁 `uv run python -m portev.batch_eval.gate --workers 2` 全绿（0 违规）。

**`pnpm test:e2e` 提示 `Executable doesn't exist`**
端到端测试用的浏览器还没有下载。运行 `pnpm --dir web exec playwright install chromium`：Windows 上是约 440 MiB 的下载，装好后约 1 GB。浏览器装在 `PLAYWRIGHT_BROWSERS_PATH` 指向的目录，没设时在 `%LOCALAPPDATA%\ms-playwright`；要放到别的盘，先设好这个变量再下载。官方地址最终指向 Google 的存储，连不上或很慢时，可以改从 `.npmrc` 所用的同一个 npm 镜像取同一份文件：

```bash
PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST=https://registry.npmmirror.com/-/binary/playwright pnpm --dir web exec playwright install chromium
```

**别的机器打不开页面，或者请求得到 `host_not_allowed`**
API 默认只在 `127.0.0.1` 和 `localhost` 这两个名字下应答，nginx 也只绑定在本机。要让别的机器访问，在 `.env` 里设置三项后重新运行 `bash infra/scripts/up.sh`：`PORTEV_HTTP_BIND`（nginx 绑定的地址）、`PORTEV_ALLOWED_HOSTS`（对方在浏览器里输入的主机名）、`PORTEV_PROXY_KEY`（一串足够长的随机字符，例如 `openssl rand -hex 32` 的输出）。

**`bash infra/scripts/up.sh` 报 `failed to resolve source metadata for docker.io/library/python:...`**
构建镜像要先从 Docker Hub 取基础镜像的元数据，这一步需要能连上 `registry-1.docker.io`。Docker Hub 直连不通时，打开系统代理后重试（Docker Desktop 沿用系统的代理设置）；或者先从别处取到基础镜像，再打上 Dockerfile 里的名字，之后构建不再访问 Docker Hub：

```bash
docker pull public.ecr.aws/docker/library/python:3.12-slim-bookworm
docker tag public.ecr.aws/docker/library/python:3.12-slim-bookworm python:3.12-slim-bookworm
```

`node:26.15.0-bookworm-slim` 与 `nginx:1.30.9-alpine` 同样处理，`ghcr.io/astral-sh/uv:0.11.7` 直接拉取即可。

**`bash infra/scripts/up.sh` 构建前端镜像时 `pnpm install` 很慢或超时**
镜像里的 `pnpm install` 从 `registry.npmjs.org` 取包。网络不通时，在仓库根目录的 `.env` 里把 `PORTEV_NPM_REGISTRY` 指向可用的镜像，例如 `https://registry.npmmirror.com/`，再重新运行；`.env` 不入库，模板见 `.env.example`。

## 贡献方式

1. 运行 `bash infra/scripts/bootstrap.sh` 完成本地准备，它会安装提交钩子。
2. 提交前执行与持续集成相同的检查，全部通过后再提交：

   ```bash
   uv run ruff format --check . && uv run ruff check . && uv run pyright && uv run pytest
   uv run python contracts/generate.py --check
   pnpm format:check && pnpm lint && pnpm typecheck && pnpm test:coverage && pnpm build
   ```

   涉及容器栈或前端页面时，再跑一遍 `pnpm test:all`。改了领域内核时，用 `PORTEV_HYPOTHESIS_PROFILE=thorough uv run pytest tests/test_invariants.py` 把不变量多搜几遍。

3. 提交信息使用 [Conventional Commits](https://www.conventionalcommits.org/)，用英文书写。
4. 方案文档没有写明、或与实际情况冲突的技术选择，记入 [`docs/adr/`](docs/adr/README.md)。
5. 报告问题时附上复现步骤、预期行为和实际行为。
6. 新引入会下载或缓存内容的工具（包管理器、浏览器、模型权重等）时，把它的目录变量登记到“配置说明”里的目录表，放到非系统盘的约定目录下（[决策记录 0025](docs/adr/0025-e-drive-storage-for-caches-packages-and-docker.md)）。

## 许可证

[Apache License 2.0](LICENSE)。可以自由使用、修改和分发，需要随附许可证、保留原有声明，并注明对源文件的重大修改。各 Python 包与前端包的元数据里声明的 SPDX 标识是 `Apache-2.0`。

## 相关文档

- [技术架构设计](docs/全新系统搭建方案-1-技术架构设计.md)
- [核心模块构建方案](docs/全新系统搭建方案-2-核心模块构建方案.md)
- [数据库与数据流设计](docs/全新系统搭建方案-3-数据库与数据流设计.md)
- [开发路线图](docs/全新系统搭建方案-4-开发路线图.md)
- [调研与基线](docs/调研与基线.md)：规则口径、数据字典与验收目标
- [契约说明](contracts/README.md)与[事件目录 v1](contracts/events/catalog.v1.md)
- [工程文档与使用指南索引](docs/guides/README.md)：
  - [架构说明与数据流总览](docs/guides/architecture.md)
  - [OpenAPI 与事件目录指引](docs/guides/api-and-events.md)
  - [充电优化插件开发指南](docs/guides/charging-plugin-guide.md)（配套可运行示例 [`examples/charging_plugin/`](examples/charging_plugin/README.md)）
  - [数据字典与场景包说明](docs/guides/data-dictionary-and-scenario-packs.md)
  - [运维与评审操作手册](docs/guides/operations-and-reviewer-manual.md)（含 30 分钟跑通路径与 90 秒评审记录表模板）
- [架构决策记录（0001–0045）](docs/adr/README.md)

## 致谢

设计参考了四个开源项目：[port-logic](https://github.com/maebied23/port-logic)（后端骨架）、[PortDB](https://github.com/JFrusher/PortDB)（实时推送与三维）、[MutiRLScheduler](https://github.com/shu3777/MutiRLScheduler)（策略接口与强化学习）、[Opti-VGI](https://github.com/argonne-vci/Opti-VGI)（充电优化分层）。
