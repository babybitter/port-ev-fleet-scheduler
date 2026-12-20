# 契约

前后端、仿真进程与 API 之间传递的每一种数据，都先在这里写成 JSON Schema，再由脚本生成各语言的模型。Schema 是唯一的来源：生成的文件不要手工修改，改 Schema 然后重新生成。

## 目录

| 路径                            | 内容                                                       |
| ------------------------------- | ---------------------------------------------------------- |
| `schemas/<名称>.v<主版本>.json` | 契约本体。一个文件只有一个根模型，根模型的名字写在 `title` |
| `examples/`                     | 样例，与 Schema 同名。第二个样例在名字后面加 `--` 和用例名 |
| `events/catalog.v1.json`        | 事件目录：类别、主体、界面上的中文名                       |
| `events/catalog.v1.md`          | 由目录和事件 Schema 生成的可读版本                         |
| `openapi/openapi.json`          | API 当前提供的 OpenAPI 文档快照                            |
| `generate.py`                   | 生成脚本                                                   |

现有的二十四份契约：

| 契约             | 根模型            | 用途                                                                                              |
| ---------------- | ----------------- | ------------------------------------------------------------------------------------------------- |
| scenario         | `Scenario`        | 一次运行的完整输入，由 API 从主数据装配后交给仿真进程                                             |
| config           | `ConfigVersion`   | 配置版本，按 `kind` 分为目标权重和求解设置两种                                                    |
| kpi-summary      | `KpiSummary`      | 一个运行在一个场景上的 KPI，字段与 `baseline_summary.csv` 对齐                                    |
| kpi-task-result  | `KpiTaskResult`   | 单个任务的结果，字段与 `baseline_task_results.csv` 对齐                                           |
| charging-problem | `ChargingProblem` | 充电优化插件的输入                                                                                |
| charging-plan    | `ChargingPlan`    | 充电优化插件的输出                                                                                |
| sim-event        | `SimEvent`        | 事件，按 `type` 区分 33 种，见[事件目录 v1](events/catalog.v1.md)                                 |
| error            | `ErrorResponse`   | API 回答的每一个错误，`code` 是客户端据以行动的稳定错误码                                         |
| session          | `Session`         | 打开会话的应答：角色、CSRF 令牌、剩余秒数                                                         |
| session-request  | `SessionRequest`  | 打开会话的请求，可以不带管理员口令                                                                |
| command-request  | `CommandRequest`  | 发给运行的命令：客户端生成的命令号、它看到的版本号、动作与参数                                    |
| command          | `Command`         | 命令的回执：排队中、已确认、被拒绝或失败，以及到达的版本号或被拒绝的原因                          |
| run-request      | `RunRequest`      | 创建一次仿真的请求：场景号、策略名、可选配置版本和随机种子                                        |
| accepted         | `Accepted`        | 异步写请求的 `202` 应答：入队的 `run_id` 与 `job_id`                                              |
| advance-request  | `AdvanceRequest`  | 推进仿真的参数：`to_min`（置空推进到下一决策点）与可选耗时上限 `time_limit_s`                     |
| run              | `Run`             | 运行的当前视图：来源、进度、当前/最近作业摘要、持有运行的 Worker 状态与心跳延迟                   |
| job              | `Job`             | 仿真作业记录：操作、参数、状态、重试次数、已落库批次数、错误码与是否可重试                        |
| capabilities     | `Capabilities`    | API 对外暴露的 Worker 能力：可用策略及版本、状态格式、背压窗口、已测规模上限与代码指纹            |
| snapshot         | `Snapshot`        | 可序列化的仿真引擎与世界状态存档格式                                                              |
| heartbeat        | `Heartbeat`       | Worker 心跳消息（协议包络）                                                                       |
| worker-request   | `WorkerRequest`   | API 发往 Worker 的 JSON 行协议请求（`run.load` / `advance` / `inject` / `observe` / `cancel` 等） |
| worker-reply     | `WorkerReply`     | Worker 发回 API 的 JSON 行协议应答（`batch` / `refused` / `capabilities` / `heartbeat`）          |
| ws-request       | `WsRequest`       | WebSocket 客户端请求（`ping` / `subscribe` / `unsubscribe`）                                      |
| ws-frame         | `WsFrame`         | WebSocket 服务端推送帧（`hello` / `pong` / `snapshot` / `events` / `stats` / `error`）            |

WebSocket 与回放读端点（`GET /api/v1/runs/{run_id}/events`、`GET /api/v1/runs/{run_id}/snapshots`）均已纳入契约。已接入命令处理器：`disturbance.inject`（`args` 为 `scenario.v1.json` 的 `Disturbance` 记录，校验预期版本号）、`observation.ingest`（遥测与质量用例，校验预期版本号，按 `(run_id, source, event_id)` 去重并写入 `observation_receipt`）和 `run.cancel`（`args` 为空，任意版本号生效）。

## 修改一份契约

1. 改 `schemas/` 里的 Schema。改了字段就同步改 `examples/` 里的样例，样例是两边测试共用的。
2. 运行生成脚本，把列出的产物一起提交：

   ```bash
   uv run python contracts/generate.py
   ```

   ```
   contracts: wrote 2 of 31 generated files.
   ```

   写入的文件数取决于改动范围。脚本先写契约的产物，再导入 API 应用生成 OpenAPI 快照，所以路由的改动也会在这里体现。

3. 新增或删除一种事件时，还要改 `events/catalog.v1.json`，以及 `libs/contracts/src/portev/contracts/__init__.py` 里的 `SimEvent` 联合和导出。测试会拦住漏改的地方。

只检查不写入：

```bash
uv run python contracts/generate.py --check
```

```
contracts: 55 generated files are up to date.
```

产物与契约不一致时，脚本以退出码 1 结束，并列出缺失、过期或多余的文件。持续集成在每次提交上运行这条检查；提交钩子在改动 `contracts/`、API 路由或生成器版本时也会运行它。

## 产物在哪里

| 位置                                             | 语言       | 内容                                                     |
| ------------------------------------------------ | ---------- | -------------------------------------------------------- |
| `libs/contracts/src/portev/contracts/generated/` | Python     | 每份 Schema 一个模块，加事件目录                         |
| `web/src/shared/api/generated/`                  | TypeScript | 每份 Schema 一个文件，加事件目录、带类型的样例、API 类型 |

Python 侧从 `portev.contracts` 导入，例如 `Scenario`、`parse_event`；TypeScript 侧从 `web/src/shared/api/generated/` 导入，例如 `SimEvent`、`eventInfo`。

## 写 Schema 时的约定

- **鉴别联合写成“信封加收窄”**：先定义所有变体共有的字段，再让每个变体用 `allOf` 引用它，并把区分字段写成 `const`。生成脚本会把每个变体合并成独立的完整对象，再交给代码生成器。
- **枚举直接写在字段上**，不要为它单独建一个只有枚举的定义；**数组元素不带约束**。这两种写法会让模型生成器把类型包成一层 `RootModel`，序列化后的形状就变了。
- 不要给基本类型建定义再引用它，约束要写在字段上。
- 每个字段都写 `description`，它会进入生成的代码。

取舍的理由见[决策记录 0008](../docs/adr/0008-contract-layout-and-code-generation.md)。

## 独立对比接口 v1.0

接口由 `portev.api.lab:app` 单独提供。运行时 `GET /lab/openapi.json` 描述查询参数，`GET /lab/health` 返回版本。主 API 的生成快照仅记录业务路由。前端客户端为 `web/src/shared/api/comparison.ts`，响应类型见 `web/src/features/lab/model.ts`。

`GET /lab/compare?sid=S006&seed=42&kind=1&at=130&count=5&mode=branch&charger=3` 在内存执行两次仿真。默认模式为 `dual`，其余示例值为默认值。场景限 S001 至 S030，整数种子范围 0 至 2147483647，时刻为 1 至 450 分钟，急单 1 至 12 项，桩号 1 至 3。`kind` 取 -1 无事件、0 停桩、1 急单、2 通行变慢、3 车辆延误。分叉模式必须有事件。

成功响应包含 `version`、`source`、场景、种子、模式、事件、`rule`、`window_min`、节点、道路、桩位和 `left/right`。每侧提供起止策略、版本、`summary`、按序的 `events`（序号 seq、分钟 t、类型 k、主体 id、载荷 p）、`decisions`（event_seq 关联事件）、`scores`（首行为真实已选，余行为候选）、`timings`（分钟、决策数、推进整步毫秒数）和 `replans`。重排以生效或恢复事件序号关联，`releases`、`cancellations`、`assignments` 存储关联事件序号。完工事件的 `with_travel_kwh` 包含任务关联空驶。无样本时展示空值。

错误使用 JSON 的 `detail`，参数校验失败可为 FastAPI 的字段错误列表。404 场景不存在，409 事件或决策前缀不一致，422 参数无效，429 并发上限，499 客户端断开，503 数据集或上游不可用，504 仿真超时。调用端遇到非 JSON、未知版本或缺少任务能耗时停止展示。回归入口为 `apps/api/tests/test_lab.py` 与 `apps/batch-eval/tests/test_comparison.py`。
