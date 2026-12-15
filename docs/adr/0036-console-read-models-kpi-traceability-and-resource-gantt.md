# 0036 调度台只读模型 API、KPI 事件溯源与资源甘特视图

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第五项要求交付调度台 Dashboard（`/`）与资源甘特视图，在严格保持 `apps/api` 模块隔离（禁止导入 `portev.sim`、`portev.dispatch`、`torch`）的前提下补齐后端只读查询接口，并满足以下性能与一致性约束：

1. **只读查询 API 缺口**：调度台需要拉取 30 场景目录与主数据、单运行 KPI 与基线对比、每次派单的理由与候选打分，以及车辆/任务/充电预约/会话/SOC 读模型。
2. **KPI 事件级可追溯**：页面上的准时率、任务完成数、平均/P90 逾期、充电会话、单任务能耗与余量违规等指标必须可点击展开并追溯到具体 `sim_event` 序号与明细。
3. **60 倍速三维回放与仪表盘/甘特共存零长任务**：在调度台同时展示 3D 场景、KPI 条、基线图、决策表和资源甘特时，60 倍速回放不能因为 10 Hz React 重渲染或重型 ECharts 重算导致超过 50 ms 的主线程长任务。

## 选择

1. **持久化只读查询模块与契约优先 REST 路由**
   - 新增 `libs/persistence/src/portev/persistence/read_models.py` 与 `apps/api/src/portev/api/read_models.py`（挂载到 `/api/v1`），提供五个只读接口：`GET /api/v1/scenarios`、`GET /api/v1/scenarios/{scenario_id}`、`GET /api/v1/runs/{run_id}/kpi`、`GET /api/v1/runs/{run_id}/decisions`、`GET /api/v1/runs/{run_id}/state`。
   - `GET /api/v1/runs/{run_id}/kpi` 优先读取已落库的 `kpi_result`/`kpi_task_result`，未落库时基于已提交事件与主数据实时核算（`source: "live_events"`），并附带 `<scenario_id>-BASELINE` 固定基线与按类别归集的 `event_refs` 溯源索引。
   - 全程仅依赖 `portev.contracts`、`portev.persistence` 与 `portev.eval` 纯核算契约，不引入 `portev.sim`/`portev.dispatch`/`torch`。
2. **移植 `port-logic` 调度台与甘特组件**
   - 移植 `KpiStrip.tsx` 实现可点击展开溯源事件表的 6 卡 KPI 条及 `BaselineComparisonPanel`（ECharts 基线对比柱图）。
   - 移植 `YardCanvas.tsx` 实现 `YardCanvas2D`（SVG 路网、充电站状态、集卡状态着色与点选），支持与 3D 数字孪生无缝切换。
   - 移植 `ShiftTimeline.tsx` 实现 `ResourceGanttTabs`：车辆甘特图采用轻量原生 DOM 时间轴（无外层重型 Tooltip 包装）并懒挂载非激活 ECharts 标签页（充电桩甘特、充电队列阶跃曲线、多车 SOC 对比曲线），所有区段均由事件日志纯函数派生，保证与事件日志完全一致。
   - 在 `ConsolePage` 使用 `useWorldSelect` 仅订阅粗粒度结构键，并在连续回放播放期间冻结甘特重算、仅通过事件-only 同步 + `followRun(..., { catchup: false })` 避免对尚无快照的新建运行发起 404 快照请求。

## 理由

- **后端直接读事件生成实时 KPI + `event_refs`**：让运行中与刚结束的班次无需额外批处理即可展示全部核心 KPI，并且前端点击任何指标都能定位到精确的 `seq` 序号。
- **播放态冻结甘特与非激活 ECharts 懒挂载**：彻底消除 60 倍速三维回放下的主线程抖动，同时保持 60+ FPS 与零 `>50 ms` 长任务。

## 影响

- 后端新增 `libs/persistence/src/portev/persistence/read_models.py`、`apps/api/src/portev/api/read_models.py` 与集成测试 `tests/test_api_read_models.py`，更新 `routes.py` 与 `test_app.py`；重新生成 `contracts/openapi/openapi.json` 与 `web/src/shared/api/generated/openapi.ts`。
- 前端新增 `web/src/features/kpi/*`、`web/src/features/dispatch/*`、`web/e2e/console.spec.ts`，更新 `web/src/pages/console/ConsolePage.tsx`、`web/src/shared/api/client.ts`、`web/src/shared/components/EChartPanel.tsx`（jsdom 无 2D 画布保护）、`web/vite.config.ts`（`testTimeout: 15_000`）与 `web/playwright.config.ts`（本地单 worker 避免 GPU 争抢）。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **契约与后端数据库测试**：`uv run python contracts/generate.py --check`（55 个生成文件一致）、`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`（0 错误 0 警告）、`uv run pytest --no-cov apps/api/tests/test_app.py apps/api/tests/test_runs_routes.py tests/test_api_read_models.py` 通过 `37 passed (15.69s)`。
- **前端单测与覆盖率**：`pnpm format:check`、`pnpm lint`、`pnpm typecheck` 与 `pnpm test:coverage` 全部通过，`18 files / 81 passed`（语句 `95.41%` / 分支 `85.25%` / 函数 `95.7%` / 行 `96.27%`）。
- **容器栈 E2E 验证**：`bash infra/scripts/up.sh` 重建并启动健康栈后，`pnpm test:e2e` 通过 `15 passed (49.4s)`，其中 `e2e/console.spec.ts` 在真实容器栈上完成新建 `S001` 运行、整班推进、点击 KPI 溯源到 `task.completed` 事件、2D/3D 切换与 4 类甘特/曲线校验（零控制台错误），`e2e/scene3d.spec.ts` 在完整调度台下实测稳态 `60.77 FPS`、60 倍速整班回放 `60.19 FPS`（`maxDeltaMs: 16.8 ms`、`longTasks: []`）。
