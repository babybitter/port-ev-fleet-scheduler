# 0042 全目标 KPI 验收运行器与自动化报告生成

- **状态**：已采纳
- **日期**：2026-12-15

## 问题

第四阶段第二项要求编写可一键复现的自动化验收运行器与报告生成器，在 30 个标准场景、120 个单扰动用例、复合扰动用例与 480 个数据质量用例上评估 5 档策略，并逐条对照 `docs/调研与基线.md` 第 7 节的全部 8 项 KPI 目标输出结构化 JSON 与 Markdown 验收报告。落地时有三处口径与边界需要对齐：

1. **充电排队时间的合并口径 vs 场景均值口径**：`docs/调研与基线.md` §6.3/§7 明确规定充电排队按“所有充电会话合并计算均值”（基线 214 次会话均值 `10.116 min`），而 `portev.eval` 遵循 ADR 0021 输出逐场景 `mean_charge_wait_min_per_session`，在 `batch_eval.report` 中取的是 30 个场景的算术平均；二者在会话数不均时存在差异。
2. **随机策略（`rl_policy`）的评估口径与仓库无权重约束**：仓库不提交 `.pt` 模型权重；对内部随机策略，§7 要求固定算法种子并至少重复 10 次报告均值与波动范围，同时不得把实验性 RL 分支与确定性主线策略混淆，也不得隐藏退化项。
3. **现场真人可用性项（KPI-08）与产物目录隔离**：§7 中“5 名非开发体验者至少 4 名 90 秒内完成流程”无法由自动化脚本代替真人签字，必须如实标为 `PENDING_HUMAN_TRIAL`；同时生成的 JSON/CSV/Markdown 验收报告属于可重建产物，不能提交入库也不能污染 Docker 构建上下文。

## 选择

1. **新增全目标验收运行器（`apps/batch-eval/src/portev/batch_eval/acceptance.py`）**：
   - 提供 `python -m portev.batch_eval.acceptance --out reports/acceptance --workers 4 --strict` 一键命令，并经 `portev.batch_eval.__init__` 的 PEP 562 `__getattr__` 延迟暴露 `TargetVerdict`、`evaluate_acceptance_targets`、`evaluate_480_quality_cases`、`run_full_kpi_acceptance`（避免 `runpy` 告警）。
   - 同时计算并呈现**精确合并口径（`pooled_groups`，按总任务数 / 总充电会话数 / 总完成任务数加权）**与**逐场景非加权均值 / P90 / 最差场景**，严格复用 `portev.batch_eval.report` 的配对差值与 `unfavorable` 不利差值保留机制。
   - 区分初始规划耗时与**扰动注入后触发重排的真实决策耗时（`_EventTimedDispatcher`）**，覆盖全部 120 个单扰动用例（30 场景 × 4 扰动）与 30 个复合扰动用例（将每场景的 `charger_outage` 与 `urgent_task_surge` 对齐至同一开始时刻 `max(start_min)` 同时注入）。
   - 对 `data_quality_cases.csv` 全部 480 条记录逐条运行 `SimEngine.observe` 与下一步调度验证，断言缺失/异常 SOC 车辆被隔离且不被派单且不转零值、过期充电桩被标记 `stale` 且不被预约、重复任务按 `task_id` 去重。
   - 对 `rl_policy` 在 30 场景上使用 3 个固定种子重复评估，并追加 10 种子探针重复性实验（`S001`/`S006`/`S015`），完整报告均值、区间、决策 P95 与零余量违规。
2. **产物忽略与构建上下文隔离（`.gitignore`、`.dockerignore`）**：
   - 将 `reports/` 加入 `.gitignore`（与 `var/rl_models/` 同属可重建产物）与 `.dockerignore`，避免报告产物入库或膨胀容器构建上下文。

## 理由

- **合并口径与逐场景口径并列**：既保证与《调研与基线》§6.3/§7 基线表（214 次会话 `10.116 min`）逐格可比，又保留 ADR 0021 / `batch_eval` 既有逐场景均值口径，不破坏任何已有测试或前端展示逻辑。
- **真实扰动后重排计时**：`fcfs_baseline` 与 `rolling_heuristic` 在 `t = 0` 即完成初始派单；单扰动测试在 `engine.inject(disturbance)` 后挂载计时标记，避免用 `t = 0` 初始规划时延冒充事件重排响应时间。
- **不造假、不隐藏退化**：`KPI-08` 明确输出 `PENDING_HUMAN_TRIAL`（待现场 5 人体验实测），`rl_policy` 与 `peak` 负荷组中弱于基线的指标在 JSON 与 Markdown 中原样列明。

## 影响

- 新增 `apps/batch-eval/src/portev/batch_eval/acceptance.py`、`apps/batch-eval/tests/test_acceptance.py`，更新 `apps/batch-eval/src/portev/batch_eval/__init__.py`、`.gitignore`、`.dockerignore` 与 `README.md`。
- `test_acceptance.py` 通过 2 场景切片数据包（`S001` + `S006`）在 ~80 秒内覆盖多进程/单进程、480 质量审计逻辑、复合扰动、CLI `--strict` 退出码 0/1 与 95% 分支覆盖率，不拖慢全仓 CI。

## 验收证据（2026-12-15，开发机，Windows 11，4 进程）

- **一键全量验收命令**：`uv run python -m portev.batch_eval.acceptance --out reports/acceptance --workers 4 --strict` → 退出码 **`0`**，耗时 `653.27 s`，生成 `acceptance_report.json`、`acceptance_report.md`、`standard-30/{report.json,report.csv,trials.csv,report.md}`、`disturbances_120.csv`、`disturbances_compound.csv`、`data_quality_480.csv`。
- **三重指纹**：代码 `16acf1a4cda82329f85a8a9209c74063af0df36c043c94aa6f26eb6fa4fceeff`、输入数据包 `a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3`、依赖 `uv.lock#512a258419d0`。
- **对照《调研与基线》第 7 节 8 项 KPI 实测结论（7/7 自动化项 PASS + 1 项真人体验 PENDING_HUMAN_TRIAL）**：
  - `KPI-01` 班次准时完成率（**PASS**）：`rolling_heuristic` 总体 **90.17%** / stress **80.75%** / 完成率 100.00%（最差场景 `S030` 62.50%）；`cpsat_rolling` 总体 **91.33%** / stress **83.00%**（门槛 ≥ 85% / ≥ 60%）。
  - `KPI-02` 平均逾期时间（**PASS**）：`rolling_heuristic` 总体 **2.194 min** / stress **4.952 min**（最差 `S030` 13.555 min）；`cpsat_rolling` 总体 **2.133 min** / stress **5.030 min**（门槛 ≤ 4.49 / ≤ 13.00 min）。
  - `KPI-03` 充电排队时间（**PASS**）：`rolling_heuristic` 合并 82 次会话均值 **1.743 min**（`cpsat_rolling` 2.043 min，基线 214 次会话 10.116 min，门槛 ≤ 8.09 min）。
  - `KPI-04` 单位完成任务能耗（**PASS**）：`rolling_heuristic` **12.386 kWh/任务**（`cpsat_rolling` 12.407 kWh/任务，门槛 ≤ 13.46 kWh/任务，完成率 100%）。
  - `KPI-05` 安全电量余量违规（**PASS**）：标准 30 场景（210 次运行）+ 120 单扰动（480 次运行）+ 30 复合扰动（120 次运行）+ 10 种子 RL 探针（30 次运行），全量 **0 违规**。
  - `KPI-06` 事件重排响应时间（**PASS**）：120 单扰动重排 P95：`rolling_heuristic` **0.011 ms**（Max 6.892 ms）、`cpsat_rolling` **0.015 ms**（Max 44.512 ms）、`joint_rolling` **0.012 ms**（Max 392.592 ms）、`rl_policy` **5.026 ms**（< 20 ms / < 2,000 ms）；复合扰动 P95：`cpsat_rolling` **11.439 ms**、`joint_rolling` **260.360 ms**、`rolling_heuristic` **2.139 ms**。
  - `KPI-07` 数据质量处理率（**PASS**）：**480 / 480（100.00%）**（四类故障各 120/120）。
  - `KPI-08` 评审可操作性（**PENDING_HUMAN_TRIAL**）：工程侧自动化 E2E 全绿，真人 5 人 90 秒体验留待现场评审完成。
- **随机策略 10 种子重复性（`rl_policy`）**：探针场景 `S001,S006,S015` × 10 种子，准时率均值 `7.50%`（区间 `[0.00%, 22.50%]`），单任务能耗均值 `16.893 kWh`，决策 P95 **`3.034 ms`**，安全余量违规 **`0`**。
- **自动化测试与静态检查**：`uv run pytest apps/batch-eval/tests/test_acceptance.py --cov` → `4 passed`，`acceptance.py` 分支覆盖率 **95%**；`ruff format --check`、`ruff check`、`pyright`（0 错误 0 警告）全通过。
