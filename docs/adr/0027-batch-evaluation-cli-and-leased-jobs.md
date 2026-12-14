# 0027. 批量评估 CLI、租约作业与配对对比报告

- **状态**：已采纳
- **日期**：2026-12-14

## 问题

第八项需要实现 `python -m portev.batch_eval` 批量评估命令行工具：支持多场景 × 多策略 × 多种子并行评测、基于 `evaluation_job` / `evaluation_trial` 的可续租作业与过期租约接管、按 `(scenario_id, seed)` 配对对比、按 `all` / `normal` / `peak` / `stress` 负荷分组呈现（并如实保留不利差值）、导出 CSV/JSON/Markdown（含 P90 与重排时延 P50/P95/max），以及记录代码/输入数据/依赖指纹，且 30 场景 × 3 策略需在 5 分钟内完成。

## 选择

1. **数据库租约与逐试次断点续跑（`libs/persistence/evaluations.py`）**：
   - `enqueue_job` 创建 `evaluation_job` 并预填充待跑 `(job_id, scenario_id, policy_id, seed)` 试次行（初始 `metrics = NULL`）；
   - `claim_job` 通过 `SELECT ... FOR UPDATE SKIP LOCKED` 认领 `queued` 或已超期（`lease_until <= now()`）的 `running` 作业并授予新租约；
   - 运行器每完成一次试次即在独立短事务中调用 `record_trial` 与 `renew_lease`；若中途崩溃，接管进程只需查询 `pending_trials`（`metrics IS NULL`）继续未完成试次。

2. **多进程零重复解析执行（`apps/batch_eval/runner.py` 与 `pack_scenarios.py`）**：
   - 基于 `portev.persistence.pack.read_pack` 与 `station_rows` 直接装配 30 场景契约字典（无需额外访问数据库），并以 `spawn` 进程池 `initializer` 在每个子进程初始化阶段一次性解析并缓存 `SimScenario`；
   - `_TimedDispatcher` 在策略 `decide(obs, ctx)` 外层记录毫秒级决策耗时而不侵入纯 Python 仿真内核。

3. **配对分组报告与三重指纹（`apps/batch_eval/report.py` 与 `fingerprint.py`）**：
   - 生成 `report.json`、`report.csv`（分组均值/P90 与配对差值）、`trials.csv`（逐试次原始指标）与 `report.md`；
   - 对每个非基线策略按共同 `(scenario_id, seed)` 对计算总体及 `normal` / `peak` / `stress` 分组的差值均值、`p90`、`min`、`max`，并在 `unfavorable` 与报告正文中原样保留任何劣于基线的指标；
   - 指纹同步记录 `code`（核心包源码 SHA-256）、`inputs`（数据包 `pack_hash`）与 `deps`（`uv.lock` 摘要）。

4. **配置变体与基线兼容性（`apps/batch-eval/pyproject.toml` 与 `uv.lock`）**：
   - 为 `apps/batch-eval` 补充声明 `portev-contracts`、`portev-domain`、`portev-persistence` 工作区依赖并同步更新 `uv.lock`；策略参数支持 `alias=policy@{json}` 形态以便在 `joint_rolling`/`cpsat_rolling`/`rl_policy` 合入前即可在同一套件中对比多策略配置。

## 影响与验证

- `apps/batch-eval/tests/test_batch_eval.py` 与 `tests/test_batch_eval_db.py` 覆盖指纹计算、策略规格解析、配对分组及不利差值保留、CSV/JSON/Markdown 输出、数据库租约创建/续租/过期接管，以及 30 场景 × 3 策略多进程基准（约 7.4 秒完成，远低于 300 秒上限，`fcfs_baseline` 80.00% / 5.611 min / 14.169 kWh，`rolling_heuristic` 90.17% / 2.194 min / 12.386 kWh，零电量余量违规）。
- 通过 `bash infra/scripts/test.sh` 验证更新 `uv.lock` 后的容器构建及全量测试：Python `2152 passed, 1 skipped`（分支覆盖率 `96.90%`）、前端单元测试 `31 passed`、Playwright 端到端 `11 passed`。
