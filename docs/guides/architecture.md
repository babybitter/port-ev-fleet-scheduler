# 架构说明与数据流总览

本文档概述 `port-ev-fleet-scheduler`（港区电动集卡任务派发与协同充电调度系统）的进程拓扑、模块依赖边界、异步仿真链路、前端实时三维架构与部署形态。

## 1. 系统上下文与进程拓扑

对比页面和指挥中心使用独立 FastAPI 进程 `portev.api.lab:app`。主应用不挂载该路由。实验服务在请求内调用 `portev.batch_eval.comparison`，上限两个并发计算，断开或超时后在步间取消。业务 Worker 通过只读能力握手预热，握手期间不可分配给运行。管道断开后只在原有时限内重试一次能力查询，业务指令仍按原有的审批、幂等和版本规则处理。任务回收由 `FleetWorld.reopen_unstarted` 执行，只有实验模式启用。标准 Worker 的预告停桩、快照和调度窗口保持原行为。详见 [ADR 0046](../adr/0046-isolated-comparison-and-reproducible-reports.md)。

系统面向单码头单班次（10 辆电动集卡、3 个充电位、40 项运输任务、480 分钟班次、12 节点 17 条双向边路网），采用**控制面与计算面严格隔离**的容器化微服务架构：

```text
Browser (React 19 + Three.js/R3F + ECharts + Ant Design 6)
   │  HTTP (/api/*) & WebSocket (/ws, subprotocol events-v1)
   ▼
nginx 1.30.9 (web 容器, 只读根文件系统, 静态资源 + 反向代理 + X-PORTEV-Proxy)
   ├── /lab/ → lab:8001 (只读标准包，每个请求独立创建双轨世界，无业务库连接)
   │
   ▼
FastAPI + Uvicorn (api 容器, 非 root uid=10001, 只读根文件系统, 零 PyTorch)
   ├── HTTP/WS 事件循环 (零仿真计算, 仅校验/入队/查询/推送)
   ├── CommandLoop + JobLoop (PostgreSQL 发件箱与租约作业调度)
   ├── EventHub (PostgreSQL LISTEN/NOTIFY + 周期补读 + 每客户端有界队列)
   ├── EvaluationJobStore / ChargingJobStore (后台线程池, 按需导入)
   └── WorkerPool (multiprocessing spawn 子进程池, 单运行绑定, 心跳与超时强杀)
          │  JSON 行协议 (stdin/pipe, 8 批背压窗口)
          ▼
       SimWorker 子进程 (portev.worker.entry.serve)
          ├── 纯 Python 离散事件内核 (domain / sim / dispatch / eval)
          ├── 充电优化插件与联合策略 (heuristic / milp_pulp / cpsat / joint_rolling / cpsat_rolling)
          └── 按需惰性加载 MAPPO 推理 (rl_policy -> PyTorch CPU, 仅选中时导入)
   │
   ▼
PostgreSQL 17.12 + btree_gist (db 容器, 仅挂载 Docker 命名卷 pgdata)
```

### 关键隔离与防阻塞规则

1. **API 进程零仿真内核、零 PyTorch**：`apps/api` 顶层严禁导入 `portev.sim`、`portev.dispatch`、`portev.domain`、`portev.batch_eval` 或 `torch`（由 `test_api_imports_no_simulation_or_worker_internals` 自动化守卫）；生产 API 镜像通过 `uv sync --package portev-api` 构建，彻底不含 PyTorch。
2. **请求只入队不计算**：`POST /api/v1/runs`、`/advance`、`/snapshot`、`/jobs/{id}/retry`、`/commands`、`/evaluations` 一律落库入队后立即返回 `202`（或 `201` 命令回执），不在请求线程执行仿真或重求解。
3. **决策点整批原子落库**：每个决策点在一个数据库事务内批量写入事件、状态投影、SOC 日志、决策理由与快照，提交后再发 `batch.ack` 释放 Worker 的 8 批背压窗口。
4. **纯 Python 内核零 I/O**：`libs/domain`、`libs/sim`、`libs/dispatch`、`libs/eval` 由 `test_purity.py` 强制校验无文件、网络、系统时钟、数据库或第三方包依赖，保证跨平台同种子逐事件确定性复现。

## 2. 工作区模块分层

| 目录               | 包名                 | 职责与依赖边界                                                                                                                                                                |
| ------------------ | -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `libs/domain`      | `portev.domain`      | 实体、6 种强类型物理量单位（`Minutes`/`Kilometres`/`KilowattHours` 等）、不变量与能量模型；零外部依赖                                                                         |
| `libs/sim`         | `portev.sim`         | 离散事件堆、时钟、独立随机流、状态机（车辆/任务/充电桩）、扰动与数据质量治理、快照导出/续算锁定；仅依赖 `domain`                                                              |
| `libs/dispatch`    | `portev.dispatch`    | 策略注册表、`fcfs_baseline`、`rolling_heuristic`；仅依赖 `domain` 与 `sim`                                                                                                    |
| `libs/eval`        | `portev.eval`        | 从事件流派生逐任务结果、充电会话与 20+ 项 KPI（支持与参考 CSV 逐格对齐）；仅依赖 `domain` 与 `sim`                                                                            |
| `libs/charging`    | `portev.charging`    | `ChargingOptimizer` / `ProblemSource` / `PlanSink` 协议、插件注册表与回退链、独立硬约束校验器、一致性套件、`heuristic`/`milp_pulp`/`cpsat` 及 `joint_rolling`/`cpsat_rolling` |
| `libs/rl`          | `portev.rl`          | `PortEvFleetEnv`（Gymnasium）、共享 MLP+Transformer MAPPO 训练器、确定性 checkpoint 与零 PyTorch 惰性代理 `portev.rl.lazy`                                                    |
| `libs/contracts`   | `portev.contracts`   | 由 `contracts/schemas/*.json` 生成的 Pydantic v2 模型，跨进程唯一 DTO 真相源                                                                                                  |
| `libs/persistence` | `portev.persistence` | SQLAlchemy 2 模型（32 张表）、Alembic 迁移（`0001`–`0007`）、数据包校验导入、命令发件箱、作业/事件/快照/回放/配置/评估读写                                                    |
| `apps/worker`      | `portev.worker`      | 独立仿真子进程入口、JSON 行协议、心跳、背压窗口与状态投影                                                                                                                     |
| `apps/api`         | `portev.api`         | FastAPI 应用工厂、会话/CSRF/主机防护、运行/作业/命令/只读模型/不可变配置/异步评估/充电优化路由、WorkerPool、JobLoop 与 EventHub                                               |
| `apps/batch-eval`  | `portev.batch_eval`  | 多进程批量评估 CLI、CI KPI 回归门禁（`gate`）、全目标 KPI 验收（`acceptance`）与性能/并发/内存压测（`performance`）                                                           |
| `apps/train`       | `portev.train`       | 离线确定性 MAPPO 训练 CLI，输出 `.pt` 权重、`.curve.json` 并支持登记至 `rl_model` 表                                                                                          |
| `web/`             | `@portev/web`        | React 19 + TypeScript 6 + Vite 8 前端：外部 `WorldStore`、三维港区与回放台、调度台、充电配置、评估实验室                                                                      |
| `contracts/`       | —                    | 24 份版本化 JSON Schema、55 份自动生成产物、`events/catalog.v1.md` 与 `openapi/openapi.json`                                                                                  |

## 3. 端到端数据与控制流

1. **场景入库**：`portev.persistence.pack` 就地读取 `docs/数据集` 的 11 个 CSV 与 `manifest.json`（不复制），校验主外键、时间窗、路网连通性、参考结果一致性并写入包哈希后原子入库。
2. **创建与推进运行**：`POST /api/v1/runs` 写入 `sim_run` 与 `sim_job(run.start)` → `JobLoop` 认领作业、向 `WorkerPool` 申请子进程并加载场景与不可变配置版本 → Worker 在每个决策点发出事件批 → `batches.keep` 单事务落库并触发 PostgreSQL `pg_notify` → `EventHub` 推送给已订阅 `/ws` 的浏览器。
3. **实时交互与确认流**：调度员经 `POST /api/v1/runs/{run_id}/commands` 注入 4 类扰动或 4 类数据质量故障（幂等 `command_id` + 乐观锁 `expected_revision`）→ `CommandLoop` 校验并入队控制作业 → `JobLoop` 在下一决策点转发至 Worker 重排；审批计划经 `POST /api/v1/runs/{run_id}/plans/{plan_id}/decision` 校验 `base_revision` 并写入 `user_action` 审计表。
4. **前端三维零重渲染回放**：`/ws` 帧先入 0.25 s 播放缓冲，经纯函数 `apply` 归并至 React 之外的 `WorldStore`；HUD 以 10 Hz 节流订阅，Three.js `useFrame` 每帧直读 `WorldStore` 完成路径插值与单 Draw-Call 实例化贴图图集 SOC 标牌刷新；回放台拖动使用代数计数器丢弃过期快照响应，确保 `< 1 s` 呈现目标时刻状态。
