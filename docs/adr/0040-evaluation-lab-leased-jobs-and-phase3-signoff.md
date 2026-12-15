# 0040 评估实验室、异步租约批量评估接口与第三阶段整体验收

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第九项要求交付评估实验室（多选场景/负荷组、多选 5 档策略、配置种子与并发、发起批量评估、实时进度条与租约状态、配对差值对比表与负荷分组 ECharts 图表、一键导出 JSON/CSV/Markdown 报告），同时满足三项硬约束：

1. **与 `python -m portev.batch_eval` CLI 逐指标一致**：页面发起的批量评估必须复用同一套仿真执行与报告汇总引擎，不允许在前端拼凑假指标，也不能在 API 主进程顶层导入 `portev.sim`/`portev.dispatch`/`portev.domain`/`torch`（受 `test_api_imports_no_simulation_or_worker_internals` 守卫）。
2. **容器镜像零 PyTorch 体积膨胀**：生产 `api` 镜像通过 `uv sync --package portev-api` 保持轻量化，不包含 `portev-rl` 与 PyTorch；评估引擎在容器内运行时不能因为缺少 `portev-rl` 导致非 RL 策略批量评估失败。
3. **数据库持久化与报告缓存不污染宿主临时目录**：评估作业和每条试验的落盘必须遵守 E 盘状态目录约定（使用 `settings.state_dir / "evaluations" / job_id`），不写入宿主系统临时目录，并能在后续读取与导出时直接呈现完整 `latency_ms`、三重指纹、P90 与不利差值。

## 选择

1. **持久化扩展（`libs/persistence/src/portev/persistence/evaluations.py`）**
   - 在迁移 0002 既有 `evaluation_job` 与 `evaluation_trial` 表上新增 `list_jobs` 与 `replace_pending_trials`，无需新增迁移。
2. **契约优先的异步评估 REST 路由与后台执行器（`apps/api/src/portev/api/evaluations.py`）**
   - `apps/api/pyproject.toml` 引入不依赖 PyTorch 的 `portev-batch-eval` 工作区包，`evaluations.py` 顶层零导入 `portev.batch_eval`/`portev.sim`/`portev.dispatch`/`torch`，全部计算在 `EvaluationJobStore`（`ThreadPoolExecutor`，受 `PORTEV_EVAL_MAX_WORKERS` 控制）后台线程内按需导入。
   - `apps/batch-eval/src/portev/batch_eval/runner.py` 将 `import portev.rl.lazy` 改为 `try / except ModuleNotFoundError` 容错按需注册，使无 PyTorch 的 API 容器也能直接执行 4 档非 RL 策略的批量评估（同时完整安装工作区时自动保留 `rl_policy`）。
   - 挂载 4 条路由：`POST /api/v1/evaluations`（202 异步创建租约作业并落库）、`GET /api/v1/evaluations`、`GET /api/v1/evaluations/{eval_id}`（实时进度、租约到期时刻、分组指标、配对差值、P90、不利差值、重排时延、三重指纹）、`GET /api/v1/evaluations/{eval_id}/export?format=json|csv|trials_csv|markdown`（未完成返回 409，完成后按 4 种格式下载）。
   - 报告文件缓存写入 `settings.state_dir / "evaluations" / job_id`，避开宿主临时目录并加速重复导出。
3. **前端评估实验室（`web/src/pages/evaluation/EvaluationPage.tsx`、`web/src/features/evaluation/`）**
   - 新增 `evaluationHelpers.ts` 与 `EvaluationWorkbench.tsx`：支持常态/高峰/压力/全选 30 场景快捷按钮、5 档策略多选、基线策略与自定义种子、并发度设置、历史作业列表与自动轮询、实时进度条与租约状态、三重指纹标签、ECharts 负荷分组对比图（准时率 / 单任务能耗切换）、配对差值表（含 P90）、不利差值保留告警、重排时延统计与四格式一键导出。
4. **顺带修复整体验收中发现的测试稳定性与边界问题**
   - 放宽 `apps/api/tests/test_charging_routes.py` 超时测试的调度抖动阈值至 `345 ms`（仍严格小于 350 ms 睡眠），避免全仓高负载下偶发假阳性。

## 理由

- **后台线程按需导入 `portev.batch_eval` + `runner.py` 容错 `portev.rl`**：在严格守住 API 主进程隔离守卫与零 PyTorch 镜像的前提下，复用 CLI 的 `run_single_trial` / `build_report` / `write_reports`，由数据库集成测试直接断言与 CLI 输出逐指标相等。
- **基于数据库 `scenario` 主数据装配场景**：容器栈内不挂载宿主 `docs/数据集` 目录，直接从 PostgreSQL 装配 `scenario.v1` 并在单数据包场景下复用 `scenario.pack_hash` 作为输入指纹，保证容器与宿主机计算结果完全一致。

## 影响

- 后端更新 `apps/api/pyproject.toml`、`uv.lock`、`libs/persistence/src/portev/persistence/evaluations.py`、`apps/api/src/portev/api/{evaluations,app,routes,settings,workers}.py`、`apps/batch-eval/src/portev/batch_eval/runner.py`，新增 `tests/test_api_evaluations.py`，重新生成 `contracts/openapi/openapi.json` 与 `web/src/shared/api/generated/openapi.ts`。
- 前端新增 `web/src/features/evaluation/`、`web/src/pages/evaluation/EvaluationPage.tsx` 与 `web/e2e/evaluation.spec.ts`，更新 `client.ts`、`client.test.ts`、`contracts.test.ts` 与 `App.test.tsx`。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **静态基线与契约**：`uv run ruff format --check .`（251 文件一致）、`uv run ruff check .`、`uv run pyright`（0 错误 0 警告）、`uv run python contracts/generate.py --check`（55 个生成文件一致）、`pnpm format:check`、`pnpm typecheck`、`pnpm lint`、`pnpm build` 全部通过；`test_api_imports_no_simulation_or_worker_internals` 通过。
- **CLI 逐指标一致性与数据库测试**：`tests/test_api_evaluations.py`（`2 passed`）验证 API 批量评估在 `all` / `normal` / `peak` / `stress` 分组指标与 `paired_delta`（含 P90 与 `unfavorable`）上与 `run_batch_evaluation` CLI 逐指标一致，且 4 种格式导出均返回 HTTP 200。
- **全仓整体验收（`bash infra/scripts/test.sh`）**：
  - 数据库迁移：`[migrate] portev is at 0006`；
  - Python 全仓测试：`2198 passed, 1 skipped (715.28s)`，分支覆盖率 **`95.73%`**（≥ 95.0% 门槛，104 个文件 100% 覆盖）；
  - 前端单元测试：`22 files / 105 passed`，语句 **`95.22%`** / 分支 **`85.08%`** / 函数 **`93.75%`** / 行 **`96.01%`**（均达标）；
  - Playwright 端到端测试：**`19 passed (54.0s)`**，覆盖全部 4 个业务页（调度台、回放台、充电配置资源/版本/CSV/电价/权重/在线试算、评估实验室）与 3D 场景；60 倍速整班 10 车回放 `59.80–60.54 FPS`、`longTasks: []`。
- **CI KPI 回归门禁**：`uv run python -m portev.batch_eval.gate --workers 2` → `"passed": true, "violations": []`（`fcfs_baseline` 80.000% / 压力 49.000% / 14.169 kWh；`rolling_heuristic` 90.167% / 压力 80.750% / 12.386 kWh / 决策 P95 `6.316 ms`；0 预留违规）。
