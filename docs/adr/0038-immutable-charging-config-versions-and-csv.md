# 0038 不可变充电配置版本与 CSV 双重校验导入导出

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第七项要求充电配置页支持资源（充电站、充电桩）、版本管理与 CSV 导入导出，并满足以下约束：

1. **不可变版本与历史可复现**：任何一次保存都必须生成新的 `config_version_id`，旧版本永不覆盖，仿真运行引用任意历史 `config_version_id` 即可复现当时的充电行为；版本号须单调递增且对使用者可见。
2. **前后端一致的领域校验**：充电站容量上限、桩可用时段、桩与站节点一致、重复编号、分时电价覆盖与重叠、目标权重正负等规则必须在浏览器端即时拦截，同时在服务端作为最终防线再校验一次，两端规则与文案不能分叉。
3. **CSV 作为跨团队交换格式**：桩清单需支持严格表头的 CSV 导入/导出，导入时先在浏览器端做结构与数值解析，再把原文提交服务端复核，任何一端失败都要给出可读原因。

## 选择

1. **复用迁移 0002 的 `config_profile` + `tariff_period`，不新增表（`libs/persistence/src/portev/persistence/charging_config.py`）**
   - 迁移 0002 已为 `config_profile` 建好 append-only 触发器并通过外键关联 `tariff_period(config_version_id, seq)`，直接在其上实现 `validate_version` / `create_version` / `read_version` / `list_versions`，`config_version_id` 格式为 `CFG-V{version:04d}-{uuid6}`。
   - 校验器是纯函数集合（`validate_stations` / `validate_chargers` / `validate_tariff` / `validate_weights`），全部失败原因统一抛 `ConfigRefused`，由 API 层映射为 `422 validation_error`。
2. **新增 4 条 REST 路由（`apps/api/src/portev/api/configs.py`）**
   - `GET /api/v1/configs`、`GET /api/v1/configs/{config_version_id}`、`POST /api/v1/configs`（201，返回 `version` + `diff_from` + 字段级 `diffs`）、`POST /api/v1/configs/import-csv`。
   - 写操作经 `require_session`，契约由 `contracts/generate.py` 同步生成 OpenAPI 与 TypeScript 类型。
3. **前端草稿模型与纯函数校验（`web/src/features/charging/configValidation.ts`）**
   - `ChargingConfigDraft` 为表格行附加稳定 `_key`（Ant Design 6 已弃用 `rowKey` 函数的 `index` 参数），`validateChargingConfigDraft` 与后端规则一一对应。
   - `parseChargersCsvClient` / `chargersToCsvClient` / `generateChargersBatch` 均为纯函数，便于高密度单测。
4. **页面与面板拆分（`ResourceConfigPanel.tsx` + `pages/charging/ChargingPage.tsx`）**
   - 面板只负责编辑与展示，保存/导入/版本切换全部通过回调交给页面，页面统一处理会话续期（`ApiError.needsSession` → `openSession` 后重试）。

## 理由

- **不新建迁移**：`config_profile` 的不可变触发器与 `tariff_period` 外键已满足需求，再建一套表会引入两套不可变语义，增加维护面；选择“旧表新用”改动最小。
- **服务端 `import-csv` 只做解析与校验、不落库**：导入 CSV 是“把外部文件变成草稿”的编辑动作，落库必须走 `POST /configs` 统一入口，避免绕过版本号与差异记录。
- **客户端先解析再提交原文**：浏览器端先拦截明显错误可避免一次往返；提交原文而非解析结果是为了让服务端成为唯一真相源，防止两端解析器差异导致数据漂移。

## 影响

- 后端新增 `charging_config.py` 与 `configs.py`，`routes.py` 挂载 `configs_router`；`test_app.py` 路由清单新增 3 条；新增数据库集成测试 `tests/test_api_configs.py`（不可变触发器、7 类非法输入 422、CSV 导入）。
- 重新生成 `contracts/openapi/openapi.json` 与 `web/src/shared/api/generated/openapi.ts`。
- 前端新增 `features/charging/`（`configValidation.ts`、`ResourceConfigPanel.tsx`、`index.ts`、`charging.test.tsx`）、重写 `pages/charging/ChargingPage.tsx`、扩展 `client.ts` 与 `contracts.test.ts`、新增 `web/e2e/charging.spec.ts`。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **契约与后端数据库测试**：`uv run python contracts/generate.py --check`（55 个生成文件一致）、`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`（0 错误 0 警告）、`uv run pytest --no-cov apps/api/tests/test_app.py tests/test_api_configs.py tests/test_api_runs.py -k "capabilities_prewarm"` 通过（`test_app.py` + `test_api_configs.py` 共 `13 passed`，新增 `WorkerPool` 预热与超上限淘汰回归测试通过）。
- **前端单测与覆盖率**：`pnpm format:check`、`pnpm lint`、`pnpm typecheck` 与 `pnpm test:coverage` 全部通过，`20 files / 93 passed`（语句 `95.08%` / 分支 `85.21%` / 函数 `93.51%` / 行 `95.99%`）。
- **容器栈 E2E 验证**：`bash infra/scripts/up.sh` 重建并启动健康栈后，`bash infra/scripts/smoke.sh` 通过 `16 passed (1.29s)`，`pnpm test:e2e` 通过 `17 passed (1.0m)`，其中 `e2e/charging.spec.ts` 在真实容器栈上端到端验证负功率实时拦截、批量生成、保存不可变 V1/V2 并展示字段差异、回载 V1/V2 验证旧版本不可变性以及前后端双重校验 CSV 导入导出（零页面异常）；三维 60 倍速整班回放保持 `60.64 FPS`、`longTasks: []`。
