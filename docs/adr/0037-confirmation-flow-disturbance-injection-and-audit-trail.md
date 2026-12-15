# 0037 确认流、扰动与数据质量注入面板及审计轨迹

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第六项要求补齐计划审批确认流、扰动/数据质量注入面板与统一审计轨迹，满足以下闭环要求：

1. **乐观版本并发校验与人工审批落库**：计划审批（采纳/修改/拒绝加原因）必须同时校验请求中的 `expected_revision`、计划 `base_revision` 与当前运行 `sim_run.revision`，并在同一事务中推进 `plan.status`、递增运行版本号与写入不可变 `user_action` 审计记录；由于仿真 Worker 在实时推进时写入的 `plan` 默认标记为 `executing`，还需提供将当前版本快照为可审批 `proposed` 计划的入口。
2. **明确展示被拒原因与完整审计轨迹**：当版本号过期、计划已处理或扰动/观测参数非法时，前端必须通过回执条明确提示拒绝原因，并能在一个面板内回溯命令回执、人工审批记录与观测处置回执。

## 选择

1. **后端补齐计划提案、审批与审计路由（`libs/persistence/src/portev/persistence/read_models.py`、`apps/api/src/portev/api/read_models.py`）**
   - 新增 `GET /api/v1/runs/{run_id}/plans`、`POST /api/v1/runs/{run_id}/plans`（基于当前 `sim_run.revision` 创建 `status="proposed"` 待审批计划快照）、`POST /api/v1/runs/{run_id}/plans/{plan_id}/decision`（`SELECT ... FOR UPDATE` 行锁校验版本与非终结态，写 `user_action` 并递增 `sim_run.revision`）与 `GET /api/v1/runs/{run_id}/audit`（聚合 `command` + `command_outbox`、`user_action`、`observation_receipt` 与近期 `sim_job`）。
   - 保持 `apps/api` 零导入 `portev.sim`/`portev.dispatch`/`torch`，通过 `contracts/generate.py` 同步生成 OpenAPI 与 TypeScript 类型。
2. **前端确认流与注入组件（`web/src/features/dispatch/`）**
   - 移植 `port-logic/frontend/src/ActionReceipt.tsx` 实现 `ActionReceiptBar`（展示命令 `queued → acknowledged / rejected / failed` 及审批回执，突出展示 `拒绝原因`）。
   - 新增 `DisturbancePanel` + `commandHelpers.ts`（内置 4 类扰动与 4 类数据质量共 8 个一键模板，自动生成幂等 `command_id` 与 `expected_revision`，并提供模拟版本冲突开关）。
   - 新增 `PlanApprovalModal`（支持生成待审批计划、弹窗执行采纳/修改 JSON diff/拒绝加原因双重校验）与 `AuditTrailPanel`（命令回执、人工审批记录、观测回执三标签页），并接入 `ConsolePage.tsx`。

## 理由

- **行锁 + 双重版本校验 + 数据库 `CHECK` 约束**：避免并发审批导致重复处理或覆盖新版本状态，拒绝缺原因或修改缺差异在 Pydantic 与前端表单层同时拦截。
- **将命令构建纯函数拆至 `commandHelpers.ts`**：既方便高密度单测，也满足 React Fast Refresh 规范。

## 影响

- 后端扩展 `read_models.py` 与 `apps/api/src/portev/api/read_models.py`，更新 `test_app.py` 并新增数据库集成测试 `tests/test_api_plans_audit.py`；重新生成 `contracts/openapi/openapi.json` 与 `web/src/shared/api/generated/openapi.ts`。
- 前端新增 `ActionReceiptBar.tsx`、`AuditTrailPanel.tsx`、`DisturbancePanel.tsx`、`PlanApprovalModal.tsx`、`commandHelpers.ts`、`confirmation.test.tsx` 与 `web/e2e/confirmation.spec.ts`，更新 `ConsolePage.tsx` 与 API 客户端。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **契约与后端数据库测试**：`uv run python contracts/generate.py --check`（55 个生成文件一致）、`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`（0 错误 0 警告）、`uv run pytest --no-cov apps/api/tests/test_app.py tests/test_api_plans_audit.py` 通过 `13 passed (4.95s)`。
- **前端单测与覆盖率**：`pnpm format:check`、`pnpm lint`、`pnpm typecheck` 与 `pnpm test:coverage` 全部通过，`19 files / 85 passed`（语句 `95.03%` / 分支 `85.09%` / 函数 `94.32%` / 行 `95.92%`）。
- **容器栈 E2E 验证**：`bash infra/scripts/up.sh` 重建并启动健康栈后，`pnpm test:e2e` 通过 `16 passed (39.8s)`，其中 `e2e/confirmation.spec.ts` 在真实容器栈上端到端验证过期版本号命令被拒并在回执条明确展示原因、合法扰动命令获 `acknowledged`、生成待审批计划并审批通过后写入 `user_action` 并在审计面板可见（零页面异常）；三维 60 倍速整班回放保持 `59.93 FPS`、`longTasks: []`。
