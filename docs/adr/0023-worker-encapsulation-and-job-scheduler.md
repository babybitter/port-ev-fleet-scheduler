# 0023 Worker 封装、进程池监管与异步作业调度

- 状态：已采纳
- 日期：2026-12-14

## 问题

第一阶段只搭建了 API 壳、命令通道和表结构；第二阶段需要把纯 Python 仿真与调度内核封装到独立进程 Worker 中，并由 API 通过受控的作业队列驱动仿真，同时守住四项硬性约束：

1. **进程隔离与不变量**：`apps/api` 不能把 `portev.sim`、`portev.dispatch`、`portev.domain` 或 Worker 内部会话/投影模块导入 HTTP 主进程，只能在 `spawn` 子进程里执行。
2. **Windows 管道缓冲与卡死监管**：跨平台（尤其 Windows 约 50–64 KB 命名管道）下，子进程持续吐出事件批和心跳，API 必须防止管道写满阻塞，并在子进程崩溃或失联后把作业标记为可重试的失败，重启后能从快照续跑且事件逐条一致。
3. **非阻塞写接口与控制命令并发**：创建/推进/快照/重试写接口立即返回 `202`，`disturbance.inject` 与 `run.cancel` 命令只在事务内入队控制作业，在运行推进过程中抢占送到下一决策点或立即注入；同时取代 0014 中“API 尚无任何命令处理器”的占位结论。
4. **整批落库与既有契约/模式冲突**：真实仿真跑通后暴露了 `vehicle_soc_log` 主键缺 `seq`、`task_state.ck_task_state_actual_window` 拒绝进行中的任务、`command-request.v1--outage.json` 仍使用旧 `charger_id` 结构、以及子进程覆盖率与导入纯度检测互相干扰的问题。

## 选择

1. **进程池、独立读线程与单调心跳监管（`apps/api/src/portev/api/workers.py`）**
   - `apps/api` 仅导入 `portev.worker.entry.serve` 和 `portev.worker.protocol`（契约模型走 `portev.contracts`），通过 `multiprocessing.get_context("spawn")` 启动子进程。
   - 每个 `WorkerHandle` 配一条守护读线程持续 `poll/recv` 排空管道并写入内存队列：收到任何合法消息或 `Heartbeat` 立即用 API 自身单调时钟刷新 `_last_heard`（心跳不进业务队列）。
   - 超时分两段：冷启动尚未收到首条消息按 `worker_first_reply_timeout_s`（默认 60 s，避免 Windows 下 `spawn` 冷导入误杀），存活后按 `worker_heartbeat_timeout_s`（默认 15 s）判死并强杀；空闲超过 `worker_idle_ttl_s`（默认 300 s）由调度循环回收。
   - `WorkerPool` 按 `run_id` 缓存持有运行的 Worker（上限 `max_workers=4`）；池满时复用并重新加载最久空闲 Worker；`CapabilitiesCache` 懒查询并缓存 `worker.capabilities`，保证 `create_app()` 无外部副作用。

2. **作业队列、`JobLoop` 调度与命令处理器（`scheduler.py`、`runs.py`、`commands.py`）**
   - `POST /api/v1/runs`、`/runs/{run_id}/advance`、`/runs/{run_id}/snapshot`、`/jobs/{job_id}/retry` 校验后只写 `sim_job` 表、唤醒调度循环并返回 `202 Accepted (run_id, job_id)`。`GET /api/v1/capabilities`、`/runs/{run_id}`、`/jobs/{job_id}` 只读库和内存监管视图。
   - 注册默认命令处理器 `disturbance.inject`（按 `Disturbance` 契约校验，检查 `expected_revision`）与 `run.cancel`（`any_revision=True`，任意版本号可取消）。二者只用 `jobs.id_for(command_id)` 幂等入队 `sim_job`，并由 `CommandLoop(on_delivered=job_loop.wake)` 在事务提交后立即唤醒 `JobLoop`。
   - `JobLoop.start()` 先调用 `jobs.abandon` 将上一进程遗留的 `running` 作业标记为可重试的 `abandoned` 并复位 `sim_run.running=false`。运行 `run.advance` 期间每 50 ms 轮询 `jobs.claim_control` 转发控制作业，并在每收到非末批 `Batch` 时先调用 `batches.keep` 单事务落库，提交成功后再发 `batch.ack` 释放 Worker 的 8 批背压窗口；`BatchRefused` 映射为 `not_kept` 并逐出 Worker。

3. **两项运行期数据库修正与三项契约/工具调整**
   - **迁移 `0004` 与 `0005`**：在 `0004_vehicle_soc_log_pk.py` 将 `vehicle_soc_log` 主键改为 `(run_id, vehicle_id, seq)`；在 `0005_task_state_actual_window.py` 将 `ck_task_state_actual_window` 放宽为允许 `(NULL, NULL)`、进行中 `(actual_start_min >= 0, NULL)` 与已完工 `(actual_start_min >= 0, actual_finish_min >= actual_start_min)`，使 `task_state` 能承接中途 `started` 状态快照。
   - **契约样例与 OpenAPI**：将 `contracts/examples/command-request.v1--outage.json` 更新为 `scenario.v1.json` 的 `Disturbance` 形状；保留 `run_v1.Job` 与 `job_v1.Job` 在 FastAPI OpenAPI 组件里的显式消歧名称 `portev__contracts__generated__job_v1__Job`。
   - **子进程覆盖率统计**：在 `pyproject.toml` 的 `[tool.coverage.run]` 启用 `concurrency = ["thread", "multiprocessing"]` 与 `patch = ["subprocess"]` 直接回收真实 `spawn`/`subprocess` Worker 的覆盖率，并在纯导入隔离测试的子进程环境里清除 `COVERAGE_*`/`COV_CORE_*` 变量以避免覆盖率框架的 `sqlite3` 导入干扰纯度断言。

## 理由

- **读线程 + 队列优于直接同步 `recv`**：Worker 心跳线程可能在主步计算或大批量事件输出期间写管道；不持续排空管道会导致子进程卡在写缓冲而把心跳误判超时，单调时钟完全留在父进程也可避免跨进程时钟漂移。
- **复用空闲 Worker 与逐出最老空闲**：在已预热 Worker 上直接发送下一次 `run.load` 省去了反复 `spawn` 与导入 PyTorch/PuLP 的冷启动开销；而运行结束（`finished`/`cancelled`/`failed`）或批被拒绝后主动逐出 Worker，则避免无效占用池配额或携带脏内存状态。
- **不把控制作业的“执行完成”塞进 `CommandChannel._deliver`**：如果在命令投递事务锁行期间等待 Worker 计算或取消，事务锁持有时间会随决策周期放大；改为事务内只入队 `sim_job`、由 `JobLoop` 异步转发，既满足 0014 提出的“处理器持有行锁耗时必须短”，又实现同一套恢复、重试与审计语义。
- **用 `patch = ["subprocess"]` 替代忽略入口文件**：`__main__.py` 与 `entry.py` 承担了管道收发和标准输入退出语义，通过覆盖率子进程钩子实测比豁免更真实可靠。

## 影响

- [0014](0014-command-channel.md) 中“API 尚无任何处理器、命令一概拒绝”的占位结论已被本决策取代，其状态栏同步标明。
- `infra/docker/api.Dockerfile` 保持安装 `portev-api`（含 `portev-worker`），并更新注释说明“内核仅加载于隔离 Worker 子进程、不进入 HTTP 主进程”；`.github/workflows/python.yml` 的 `static` 作业补充运行 `apps/worker/tests`。
- 新增接口（`/api/v1/capabilities`、`/api/v1/runs`、`/api/v1/runs/{run_id}`、`/advance`、`/snapshot`、`/jobs/{job_id}`、`/retry`）已写入 OpenAPI 快照，并同步更新 `apps/api/tests/test_app.py`、`web/src/shared/api/contracts.test.ts` 与 `contracts/README.md`。
- WebSocket 订阅与实时事件推送链路将在下一份决策记录（0024）独立完成。

## 验收证据（2026-12-14，开发机，Windows 11，PostgreSQL 17.12）

- 静态与契约校验：`uv run ruff format --check .`（`195 files already formatted`）、`uv run ruff check .`（`All checks passed!`）、`uv run pyright`（`0 errors, 0 warnings, 0 informations`）、`uv run python contracts/generate.py --check`（`contracts: 51 generated files are up to date.`）。
- 无库离线测试（停止容器栈 `bash infra/scripts/down.sh` 后运行 `uv run pytest`）：`1626 passed, 490 skipped in 72.30s`。
- 含真实子进程与数据库测试：
  - `uv run pytest tests/test_api_runs.py`（`5 passed`）：验证了 `/api/v1/capabilities` 缓存、强杀工作子进程后作业标记 `failed (worker_died)` 且可通过 `/retry` 从快照恢复到事件逐条一致、过期版本号发起 `run.cancel` 在下一决策点终止运行、超限时触发 `timeout`、注入扰动与 8 批以上背压 `batch.ack`、以及启动时将遗留 `running` 作业置为 `abandoned` 并可重试。
  - `env -u PORTEV_STACK_URL uv run pytest --cov`：`2099 passed, 17 skipped in 247.55s (0:04:07)`，工作区总分支覆盖率 **`97.71%`**（达到 ≥ 95% 门限；其中 `apps/worker` 的 `entry.py` 与 `__main__.py` 均通过子进程覆盖率实测达到 91%，其余模块 100%；`libs/persistence/{scenarios,runs,jobs,batches}.py` 分支覆盖率 99.78%）。
- 全栈一键端到端验证（`bash infra/scripts/test.sh`，含重建并启动容器栈、迁移至 `0005`、Python 全量覆盖率、`pnpm test:coverage` 与 Playwright 浏览器端到端）：
  - Python：`2115 passed, 1 skipped in 305.64s (0:05:05)`，总覆盖率 **`97.71%`**；
  - 前端：`vitest` `31 passed`（`96.33%` 语句），`playwright` 端到端 `11 passed (7.7s)`，`[test] every test passed`。
