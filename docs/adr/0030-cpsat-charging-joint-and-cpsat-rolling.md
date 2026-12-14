# 0030. CP-SAT 充电插件、回退链时间预算与联合滚动/CP-SAT 调度策略

日期：2026-12-14
状态：已采纳

## 问题

第二阶段第十一项需要补齐三块能力：

1. `cpsat` 充电优化插件与多档规模基准，验证 `milp_pulp -> cpsat -> heuristic` 回退链在重负载下不会超时失守；
2. 联合滚动调度 `joint_rolling` 与约束规划滚动调度 `cpsat_rolling`；
3. 保证未通过硬约束校验或内核预演（`ctx.preview`）的方案绝不呈现给用户或写入事件流，且决策周期 P95 ≤ 2 秒。

## 选择

1. **CP-SAT 充电建模（`libs/charging/src/portev/charging/cpsat.py`）**：
   - 使用 OR-Tools `cp_model` 的 `NewOptionalFixedSizeIntervalVar` + `AddNoOverlap`（单桩互斥）+ `AddCumulative`（场站功率上限），并将时间轴按 `TIME_SCALE = 10`（0.1 分钟粒度）离散化，同时按 `(vehicle_id, rate_tier)` 共享起止时间与电价变量，避免变量爆炸。
   - 在 `milp_pulp.py` 的 `OrtoolsLinearSolver.actualSolve` 中补齐模型转换阶段的剩余时限扣减与提前中止检查，在 `registry.py` 的 `solve_with_fallback` 中为下游回退插件预留时间片，确保在 `heavy (20×5×96)` 档位 1.2–2 秒预算下 `auto` 能稳定回退到 `heuristic` 并给出全量通过独立校验的方案。
2. **模块隔离与按需注册（`libs/charging/src/portev/charging/policies.py`）**：
   - `libs/sim/tests/test_purity.py` 要求 `libs/dispatch` 仅依赖纯 Python 领域与仿真内核；`apps/api/tests/test_runs_routes.py` 要求 API 进程导入 `portev.charging` 时不得加载 `portev.sim`/`portev.dispatch`。
   - 因此将 `JointRollingDispatcher`（`joint_rolling`）和 `CpsatRollingDispatcher`（`cpsat_rolling`）放在 `portev.charging.policies` 独立模块中，不在 `portev.charging.__init__` 导入，而由 `apps/worker/src/portev/worker/identity.py` 与 `apps/batch-eval/src/portev/batch_eval/runner.py` 显式导入完成幂等注册。
3. **滚动联合优化与安全护栏**：
   - 两个策略在决策点先基于 `ctx.preview` 枚举前视窗（≤ 30 分钟、≤ 12 个高优先级任务）内可行的直达、充满与安全快充（保留 `reserve_soc_pct + 5%` 余量）候选；
   - `joint_rolling` 调用 `solve_with_fallback` + `validate_plan` 获取经校验的充电计划，将其推荐的桩分配作为联合打分偏好，最终动作仍经 `ctx.preview` 复核；
   - `cpsat_rolling` 在单步 1.2 秒预算内建立多任务-多车匹配与充电桩 `AddNoOverlap` 模型，输出动作再经 `ctx.preview` 复核；超时、无解或复核失败均安全回退至 `RollingHeuristic`。

## 理由

- 单车任务派发与充电排程耦合时，若目标函数中未服务惩罚相对 tardiness 权重过高，CP-SAT 会倾向于牺牲准时性去凑齐更多任务；将 `tardiness` 权重设为 `500`、服务奖励设为 `(4 - priority) * 5000` 后，CP-SAT 能在 30 场景上同时改善总准时率与压力负荷表现，且单步 P95 仅约 48 ms（远低于 2 秒上限）。
- 保持 `THE_CODE` 指纹元组不变、按需在 Worker 与批量评估侧注册策略，既遵守 API 与纯内核隔离测试，又让既有 Worker 协议、作业队列与批量评估无缝获得新策略能力。

## 影响

- **规模基准（2 秒预算，全部通过 `validate_plan` 独立校验）**：
  - `small (4×2×24)`：`heuristic` 0.6 ms / `milp_pulp` 90.7 ms / `cpsat` 39.8 ms（均 optimal）；
  - `port_baseline (10×3×48)`：`heuristic` 4.0 ms / `milp_pulp` 718.4 ms / `cpsat` 2004.6 ms（10/10 覆盖）；
  - `medium (15×4×78)`：`heuristic` 8.6 ms / `milp_pulp` 1806.9 ms（timeout）/ `cpsat` 2004.2 ms（15/15 覆盖）；
  - `heavy (20×5×96)`：`heuristic` 29.8 ms（20/20）/ `milp_pulp` 2204.4 ms（timeout）/ `cpsat` 2003.2 ms（20/20）；`auto` 回退链在 1.2 秒预算下自动降级至 `heuristic`（`status=fallback`，`fallback_from=milp_pulp`）。
- **30 场景配对对比（`docs/数据集`，0 预留电量违规）**：
  - `rolling_heuristic`：总准时率 **90.167%**，平均逾期 **2.194 min**，单位能耗 **12.386 kWh**，压力组准时率 **80.750%**，决策 P95 **8.62 ms**；
  - `cpsat_rolling`：总准时率 **91.333%**（+1.167 pp），平均逾期 **2.133 min**，单位能耗 **12.407 kWh**，压力组准时率 **83.000%**（+2.250 pp，S006 80%→95%、S018 95%→100%、S024 85%→90%、S030 62.5%→70%），决策 P95 **47.81 ms**（最大 97.29 ms）。
  - 如实记录 `cpsat_rolling` 准时率低于 `rolling_heuristic` 的 9 个场景：`S004`（100%→97.5%）、`S007`（100%→97.5%）、`S009`（82.5%→75.0%）、`S017`（92.5%→87.5%）、`S020`（97.5%→87.5%）、`S021`（82.5%→80.0%，但平均逾期由 6.42 降至 4.22 min）、`S022`（97.5%→95.0%）、`S025`（100%→97.5%）、`S027`（90.0%→85.0%）。
  - `joint_rolling`：总准时率 **89.583%**，压力组 **80.000%**，0 违规，决策 P95 **385.51 ms**；因每步调用跨站 `ChargingOptimizer` 回退链并偏好场站级推荐桩，在部分局部场景（如 `S004`、`S020`、`S021`、`S027`）弱于短视启发式，作为插件化联合基线保留。
- **验收证据**：
  - `uv run ruff format --check . && uv run ruff check . && uv run pyright` 全部 0 错误通过；
  - `uv run python contracts/generate.py --check`：`55 generated files are up to date`；
  - `libs/charging/tests/test_conformance_plugins.py` 与 `libs/charging/tests/test_joint_and_cpsat_policies.py` 覆盖三插件一致性、手算 TOU 最优（12.0）、重负载回退链、API/内核隔离、`ctx.preview` 拒绝与超时安全回退；
  - `portev.charging` 模块分支覆盖率 95.20%，全仓 Python 测试分支覆盖率 96.56%（≥ 95% 门槛）。
