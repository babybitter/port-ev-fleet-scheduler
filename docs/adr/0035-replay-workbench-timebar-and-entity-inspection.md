# 0035 回放台、运行列表端点与实体 ECharts 检视抽屉

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第四项要求基于 `PortDB` 的 `TimeBar`（`hud.tsx`）与 `port-logic` 的 `Evidence.tsx` 交付完整的回放台页面（`/replay`），并满足以下工程约束：

1. **后端运行列表查询**：前端进入回放台时需要列出已创建或运行中的仿真记录（支持按 `scenario_id`、`policy`、`status` 过滤及 `limit` 分页），而第二阶段仅交付了单运行读取 `GET /api/v1/runs/{run_id}`。
2. **快速拖动与 1 秒内状态呈现**：在 8 小时（480 分钟）含数千条事件的运行上拖动时间轴时，频繁异步请求不能让过期响应覆盖用户当前目标时刻，且客户端需缓存分页事件与分钟桶快照实现二次拖动毫秒级响应。
3. **不触发 Vite 500 kB 单包警报的 ECharts 实体检视**：回放台需要用 ECharts 展示车辆 SOC 轨迹与充电桩占用/停运甘特时间线，同时保持按需导入以将 `vendor-echarts` 与 `vendor-zrender` 分包控制在 500 kB 以内。

## 选择

1. **契约优先新增 `GET /api/v1/runs` 端点（`apps/api/src/portev/api/runs.py`）**
   - 抽取共享 `_run_response` / `_job_summary` 辅助函数，提供 `GET /api/v1/runs`（支持 `scenario_id`、`policy`、`status`、`limit` 1..200），同步更新 `contracts/openapi/openapi.json` 并由 `contracts/generate.py` 生成 TypeScript 客户端类型及 `listRuns` API 包装。
2. **客户端快照与事件分页缓存（`web/src/features/replay/cachedFetcher.ts`）**
   - 包装 `WorldStore.seek`（内含 `seekGen` 代数计数器，丢弃快速拖动过程中过期网络响应）：对未完结尾页以外的完整分页事件缓存 `EventPage`，对分钟桶快照缓存 `Snapshot | null`，避免反复拖动时的冗余网络请求。
3. **回放台组件体系与按需树摇 ECharts 包装（`web/src/features/replay/`、`web/src/shared/components/EChartPanel.tsx`）**
   - 移植 `PortDB/frontend/src/hud.tsx` 实现 `TimeBar`（运行选择器、刷新、LIVE 直播、播放/暂停、1x–60x 倍速切换、本地草稿防抖滑块与耗时标签）。
   - 移植 `port-logic/frontend/src/Evidence.tsx` 实现 `EventLedgerPanel`（事件族前缀筛选、实体 ID 与载荷全文筛选、当前时刻截止开关、点击时间戳一键跳转、点击主实体联动检视）。
   - 新增按需导入 `echarts/core`（`LineChart`、`BarChart`、`CustomChart` + `GridComponent`/`TooltipComponent`/`LegendComponent`/`MarkLineComponent`/`MarkAreaComponent` + `CanvasRenderer`）的 `EChartPanel`，并在 `EntityInspectorDrawer` 内分别展示车辆 SOC 轨迹 + 任务/充电会话明细、充电桩占用/停运甘特时间线 + 会话明细及任务关联事件。
   - 更新 `web/e2e/scene3d.spec.ts` 中非三维路由懒加载检查为 `/charging`，新增 `web/e2e/replay.spec.ts` 端到端验证。

## 理由

- **缓存 + 代数保护协同**：结合 `WorldStore` 原有代数丢弃机制与 `createCachedReplayFetcher` 本地事件/快照缓存，连续拖动即使产生并发请求也不会闪烁旧状态，二次拖动无需重新拉取完整事件流。
- **使用 `echarts/core` 显式注册组件**：保证生产构建产物体积可控，未引入无用图表系列代码。

## 影响

- 后端修改 `apps/api/src/portev/api/runs.py` 及测试 `apps/api/tests/test_runs_routes.py`、`tests/test_api_runs.py`；重新生成 `contracts/openapi/openapi.json` 与 `web/src/shared/api/generated/openapi.ts`。
- 前端新增 `web/src/shared/components/EChartPanel.tsx`、`web/src/features/replay/{replayData,cachedFetcher,TimeBar,EventLedgerPanel,EntityInspectorDrawer,index}` 与测试，更新 `web/src/pages/replay/ReplayPage.tsx`、`web/src/shared/api/{client,client.types,client.test}`、`web/src/test/setup.ts`（补充 jsdom `ResizeObserver`）与 `web/e2e/replay.spec.ts`。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **契约与后端 API 验证**：`uv run python contracts/generate.py --check`（55 个生成文件一致）、`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`（0 错误 0 警告）、`uv run pytest --no-cov apps/api/tests/test_app.py apps/api/tests/test_runs_routes.py tests/test_api_runs.py` 通过 `41 passed (34.93s)`。
- **前端单测与覆盖率**：`pnpm lint`、`pnpm typecheck` 与 `pnpm test:coverage` 全部通过，`16 files / 74 passed`（全局语句 `95.2%` / 分支 `85.1%` / 函数 `95.19%` / 行 `96.02%`）。
- **生产构建分块**：`pnpm build` 零 `> 500 kB` 警告，`vendor-echarts` 为 `405.54 kB`（gzip `137.70 kB`），`vendor-zrender` 为 `174.70 kB`（gzip `57.82 kB`），`PortSceneCanvas` 为 `23.57 kB`。
- **容器栈 E2E 验证**：`D:\Git\bin\bash.exe infra/scripts/up.sh` 重建并启动健康栈后，`pnpm test:e2e` 通过 `14 passed (16.9s)`，其中 `e2e/replay.spec.ts` 在真实 480 分钟 `S001` 运行上验证拖动到 `240.0m` 在 `< 1000 ms` 内响应、60 倍速回放推进、事件过滤及车辆 SOC/充电桩时间线 ECharts `<canvas>` 正常渲染（零控制台/页面异常），`e2e/scene3d.spec.ts` 实测 60 倍速整班回放 `60.02 FPS`、0 次 >50 ms 长任务。
