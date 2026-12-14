# 0026. 扰动注入、数据质量治理与快照续算锁定

- **状态**：已采纳
- **日期**：2026-12-14

## 问题

第一阶段及第六项交付了充电桩故障（`charger_outage`）这一类扰动以及 `disturbance.inject` / `run.cancel` 命令，但方案与数据集还包含另外三类扰动（`travel_time_surge`、`urgent_task_surge`、`vehicle_delay`）与四类数据质量问题（`missing_soc`、`soc_outlier`、`stale_charger_status`、`duplicate_task`），共计 120 个扰动用例与 480 个质量用例。同时需要保证：

1. 观测输入经由命令通道与 `observation_receipt` 回执台账入库，具备 `(run_id, source, event_id)` 级别幂等去重、乱序过时丢弃（`stale`）与可疑值隔离（`quarantined`，严禁把缺失/异常 SoC 归零），并在健康遥测到达后恢复可用（`applied`）。
2. 在中断恢复（从 `sim_snapshot` 续算）或突发扰动/质量事件注入时，已经开始执行的任务或已上路的物理移动（`STARTED` 与 `on_the_way`）继续锁定完成，不中途撕毁；尚未开始的工作（含前置充电已完成的 `IDLE` 队列或后续排队任务）允许重排释放。
3. 仿真内核（`libs/domain`、`libs/sim`）继续保持纯 Python 无 I/O。

## 选择

1. **纯内核实现四类扰动、四类质量门控与承诺锁**：
   - `libs/sim/fleet.py` 与 `libs/sim/world.py` 扩展车辆与充电桩状态机：`UNAVAILABLE`、`QUARANTINED`、`STALE`、`delayed_until_min`、`pending_quarantine`、`stale_pending`，以及 `ProvenanceHead(sequence, observed_at_min)` 过时门控；`world.observe_input` 统一裁决任务去重、SoC 缺失/跳变（`SOC_OUTLIER_JUMP_PCT = 20.0`）隔离与充电桩陈旧判定（`CHARGER_STALE_LAG_MIN`）。
   - `travel_time_surge` 在 `libs/sim/plans.py` 中通过 `travel_multiplier` 按活跃期间动态缩放路径时间（`1.0` 时走未缩放分支以保持既有基线浮点逐格一致）；`urgent_task_surge` 通过 `portev.sim.seeds.derived` 确定性生成加急任务并在 `eval/results.py` 的 `read_off` 中自动计入动态时间窗。
   - `vehicle_delay` 与 `quarantine` 在车处于 `IDLE`（未发车但已有后续排班）或 `MOVING_EMPTY`（去程物理在途）时，保留已完成的前置充电预约与在途 `vehicle.arrived` 事件，只撤销未开始的预约和任务队列，并通过 `locked_task_ids()` 与 `plans.py` 的隔离/不可用拒绝条件保障承诺动作不变、未承诺部分重排；全部新增状态纳入 `to_json()` / `restore()` / `_agrees()` 严格校验。

2. **跨进程契约、`run.observe` Worker 协议与 `observation_receipt` 台账**：
   - 在 `contracts/schemas/{job,run,worker-request,worker-reply}.v1.json` 中增加 `run.observe` 作业与请求变体、`observed` 停止原因、`cannot_observe` 拒绝码、`ObservationReceiptRecord` 以及 `Batch.receipts` 可选数组（默认空列表）。
   - 新增迁移 `0006_sim_job_observe_and_receipts.py`：扩展 `ck_sim_job_op` 允许 `'run.observe'`，并建立 `ix_observation_receipt_run_source_event`（`(run_id, source, event_id)`）。
   - `libs/persistence/receipts.py` 与 `batches.py` 在批落库同一事务内原子写入 `observation_receipt`；`apps/worker` 的 `HeldRun.observe` 与 `Worker` 循环支持空闲态和步间拦截（`_between_steps`）执行 `run.observe`。
   - `apps/api/scheduler.py` 注册 `observation.ingest` 命令处理器与 `run.observe` 控制流转发：先按 `(run_id, source, event_id)` 检查历史回执与在途 `sim_job`，命中则直接写入 `"duplicate"` 审计回执而不重复入队；其余情况交由 `JobLoop` 转发给 Worker 并整批落库。

## 理由

- 将 `run.observe` 设计为与 `run.inject` 对称的控制命令，复用了既有 `CommandChannel` 乐观并发/幂等与 `batches.keep` 单事务落库机制，避免在请求线程直接改写仿真内存。
- 在 `_release_work` 中按充电预约状态与车辆在途物理腿（`charge.to_charger` / `to_origin`）精确区分，解决了“前置充电刚结束处于 `IDLE` 等待发车”与“空驶赴起点途经触发延时”两类真实状态机耦合边界问题，同时不破坏原有基线事件顺序与浮点数值。

## 影响与验证

- 迁移链升级至 `0006`；24 份契约与 55 份生成产物零差异（`contracts/generate.py --check` 通过）；`ruff` 与 `pyright` 零错误。
- 在核验套件 `libs/sim/tests/test_disturbances_and_quality.py` 与 `tests/test_disturbances_and_quality_e2e.py` 中覆盖全部 120 个单扰动（按 30 场景分别经过固定策略和 `rolling_heuristic` + `eval.evaluate`，`reserve_violations == 0` 且加急任务如实计入 KPI）、全部 480 个质量用例、异常恢复/陈旧丢弃/去重、命令通道及 `observation_receipt` 台账、快照中断锁定重排。
- 在容器栈运行 `bash infra/scripts/test.sh`（镜像重编、库升级至 `0006`、带覆盖率全量测试与浏览器端到端）：Python 测试 `2146 passed, 1 skipped`（Windows 权限测试跳过），分支覆盖率 `96.75%`（超 95% 门槛）；前端单元测试 `31 passed`（语句覆盖 `96.33%`）；Playwright 端到端 `11 passed`。
