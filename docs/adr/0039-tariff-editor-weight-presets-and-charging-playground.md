# 0039 分时电价编辑器、调度权重预设与在线试算面板

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第八项要求在充电配置页补齐分时电价编辑器、调度权重预设与在线试算面板，面临三项关键工程细节：

1. **电价表与 24 小时视图双向同步**：`config_profile` 保存连续区段形式的 `tariff`（`start_min`/`end_min`/`price_per_kwh`/`period_type`），而业务人员既需要按峰谷平模板与连续区段快速配置，又需要按 00:00–23:00 的 24 小时逐时视图微调任意小时电价并与 ECharts 阶梯图联动。
2. **`charging-problem.v1` 与配置表契约的严格字段边界**：配置版本的 `tariff` 项包含 `seq` 序号，而 `POST /api/v1/charging/optimize` 所用 `ChargingProblem` Pydantic 契约声明了 `extra="forbid"`，直接透传 `seq` 会被后端以 422 拒绝；装配 `ChargingProblem` 时必须按契约显式裁剪字段。
3. **同步 200 与异步 202 双执行路径统一呈现**：`/api/v1/charging/optimize` 在 `async_mode=true` 或超同步阈值时返回 `202 Accepted` 与 `job_id`，客户端需要用统一接口封装同步方案、异步轮询、自动独立硬约束校验（`POST /api/v1/charging/validate`）以及跨试算/跨算法差异对比。

## 选择

1. **OpenAPI 客户端扩展（`web/src/shared/api/client.ts`）**
   - 新增 `listChargingAlgorithms`、`optimizeCharging`（按 `response.status === 202` 区分 `plan` / `accepted` 联合返回）、`readChargingJob` 与 `validateChargingPlan`，全部受生成契约类型约束。
2. **纯函数装配、电价投影与差异引擎（`web/src/features/charging/playgroundHelpers.ts`）**
   - 提供 `TARIFF_TEMPLATES`（8h 班次峰谷平 / 24h 工业峰谷平 / 全平价基准）、`build24HourTariffGrid` 与 `applyHourlyTariffEdit`（24 小时逐时编辑并自动合并相邻同价时段，编辑班次外小时时自动扩展 `shift_length_min`）。
   - 提供 `WEIGHT_PRESETS`（均衡调度 / 准时优先 / 电费与削峰优先 / 少排队优先）与 `WEIGHT_FIELDS` 元数据。
   - 提供 `toProblemTariff` 显式剔除 `seq` 字段，以及 `createSampleChargingProblem`、`buildProblemFromScenario`、`buildProblemFromRunState` 三种真实问题装配器。
   - 提供 `diffChargingPlans` 纯函数，对比基线与当前方案的电费/峰值功率/排队等待/排充车辆数及逐车充电会话（新增/移除/变更/不变）和被拒清单。
3. **三块解耦 UI 面板接入 `ChargingPage.tsx`**
   - `TariffEditorPanel.tsx`（模板按钮 + 班次跨度切换 + 连续时段表 + 24 小时逐时表 + ECharts 阶梯图）；
   - `WeightsPresetPanel.tsx`（4 套一键预设 + 8 项权重滑块 + 充电关联标注与实时占比）；
   - `ChargingPlaygroundPanel.tsx`（`/charging/algorithms` 回退链展示、场景/运行/JSON 三源装配、同步与 202 异步轮询、`/charging/validate` 独立硬约束校验、状态与 `fallback_from` 醒目标识、ECharts 功率+电价叠加图、自动差异高亮与多算法横向对比表）。

## 理由

- **前端显式 `toProblemTariff` 而不放宽后端契约**：保持 `contracts/schemas/charging-problem.v1.json` 与 `extra="forbid"` 的严格边界，把配置域字段与优化域字段的转换集中在纯函数中并用单测防回归。
- **用派生签名对象替代 `useEffect` 重置 JSON 草稿**：当 `draft.tariff` 或 `draft.weights` 变化时自动回落到最新装配结果，满足 React 19 `react-hooks/set-state-in-effect` 规则并避免多余重渲染。
- **复用后端既有 `/api/v1/charging/*` 全部真实路由**：不新增代理接口或前端假计算，所有求解、回退与硬约束校验均由真实后端插件与校验器执行。

## 影响

- 扩展 `web/src/shared/api/client.ts` 与 `client.test.ts`；
- 新增 `playgroundHelpers.ts`、`TariffEditorPanel.tsx`、`WeightsPresetPanel.tsx`、`ChargingPlaygroundPanel.tsx`、`playground.test.tsx` 与 `web/e2e/charging-optimize.spec.ts`，并集成至 `ChargingPage.tsx`。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **前端静态检查、单测与覆盖率**：`pnpm format:check`、`pnpm typecheck`、`pnpm lint`、`pnpm build` 全部通过；`pnpm test:coverage` 通过 `21 files / 99 passed`（语句 `95.11%` / 分支 `85.00%` / 函数 `93.51%` / 行 `95.93%`）。
- **容器栈 E2E 验证**：`bash infra/scripts/up.sh` 重建健康栈后，`bash infra/scripts/smoke.sh` 通过 `16 passed (1.16s)`，`pnpm test:e2e` 通过 `18 passed (48.3s)`；其中 `e2e/charging-optimize.spec.ts`（3.8s）在真实容器栈上验证了峰谷平模板切换、同步试算 `< 2s` 返回且独立硬约束校验 `0 余量违规`、切换权重预设后二次试算自动差异高亮、`heuristic`/`milp_pulp`/`cpsat` 三算法横向对比全部通过、勾选 `202 异步作业` 轮询真实 `CHG-` 作业完成，以及从真实持久化场景 `S001` 装配并试算通过（零页面异常）；三维 60 倍速整班回放保持 `60.50 FPS`、`longTasks: []`。
