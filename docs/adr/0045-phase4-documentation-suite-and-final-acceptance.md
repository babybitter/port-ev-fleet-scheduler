# 0045 第四阶段工程文档体系、可运行充电插件示例与全项目整体验收

## 问题

第四阶段最后一项要求在不修改仓库根下原有只读设计文档（`docs/全新系统搭建方案-1~4`、`docs/调研与基线.md`、`docs/数字技术的完整链路.md`）的前提下，交付面向开发者、运维人员与赛事评审的完整工程文档、30 分钟可跑通的充电优化插件开发指南与可运行示例插件，更新根目录 `README.md` 至最终交付状态，并跑通全仓自动化测试、覆盖率门禁与 KPI 回归门禁。

需要明确三个结构细节：

1. 新增的工程与运维指南放在哪里，既能保持原有 `docs/` 只读文件零改动，又能纳入 Prettier 格式检查与版本控制；
2. 可运行示例外挂充电插件如何演示 `portev.charging_optimizers` 第三方 entry points 发现与官方一致性套件，同时不污染根工作区锁定依赖（`uv.lock`）与全仓覆盖率统计分母；
3. `docs/调研与基线.md` 第 7 节中的人工可用性目标 `KPI-08`（5 位非开发评审 90 秒内完成核心调度体验）与长时压测时长边界如何在最终交付物中如实留痕。

## 选择

1. **新增工程指南落在 `docs/guides/`**：在 `docs/guides/` 下建立 6 份结构化文档（索引 `README.md`、架构与数据流 `architecture.md`、OpenAPI 与事件指引 `api-and-events.md`、充电优化插件开发指南 `charging-plugin-guide.md`、数据字典与场景包 `data-dictionary-and-scenario-packs.md`、运维与评审操作手册 `operations-and-reviewer-manual.md`），并将 `docs/guides` 纳入 `package.json` 的 `format` / `format:check` 检查范围。不修改任何原有 `docs/` 设计与基线文件。
2. **独立可运行示例插件落在 `examples/charging_plugin/`**：提供完整的 `portev-edf-plugin-example` 包（声明 `portev.charging_optimizers` entry point 的 `example_edf` 插件），包含独立 `pyproject.toml`、实现与测试。测试直接通过 `uv run pytest examples/charging_plugin/tests -v` 运行，调用官方 `assert_optimizer_conformance` 并模拟 `importlib.metadata.entry_points` 发现路径；通过 `importlib.import_module` 加载示例包以同时通过 `pyright` 严格检查且不改动根 `pyproject.toml` / `uv.lock`。
3. **前端单测并发上限与最终全仓验收**：在 `web/vite.config.ts` 中将 Vitest `maxWorkers` 固定为 `4`，消除 Windows 多核环境下 22 个 jsdom + V8 覆盖率工作线程并发抢占 CPU 导致的重型 Ant Design 集成用例偶发 15 秒超时；按完整验收矩阵实测全仓测试、覆盖率、KPI 门禁与离线交付包。
4. **诚实标注人工与长时压测边界**：
   - `KPI-08` 在自动化验收报告中保持 `PENDING_HUMAN_TRIAL` 状态，在 `docs/guides/operations-and-reviewer-manual.md` 中提供 90 秒评审脚本、Playwright 自动化证据及可直接填写的 5 人评审记录表模板；
   - 后端 API RSS 压测工具支持 `--soak-seconds 7200`（2 小时）、前端三维回放压测支持 `--duration-seconds 1800`（30 分钟）；本次验收记录实测的 120 秒后端连续 15 班次压测与 30 秒前端 60 倍速三维回放数据，不夸大未实际跑满的 2 小时 / 30 分钟窗口。

## 理由

- **零侵入只读目录**：将新文档集中在 `docs/guides/`，与 `docs/adr/` 一样既遵守“原有 `docs/` 方案文件不改”约束，又与 `contracts/`、`examples/` 形成清晰的交叉引用。
- **零依赖漂移的示例验证**：`examples/charging_plugin/` 不加入 `[tool.uv.workspace].members`，避免了修改 `uv.lock` 或在离线/CI 环境中引入额外解析步骤，同时仍由 `ruff`、`pyright` 与 `pytest` 验证，确保示例代码随主库演进始终保持可运行。
- **消除测试基础设施抖动**：在 `web/vite.config.ts` 限制 `maxWorkers: 4` 后，前端覆盖率单测耗时从 176 秒（且 5 项因 CPU 饥饿超时/竞态失败）降至 35 秒且 22 文件 / 105 用例 100% 稳定通过，对本地开发与 GitHub Actions Linux CI 同样有效。

## 影响

- 新人可在 30 分钟内依据 [运维与评审操作手册](../guides/operations-and-reviewer-manual.md) 启动容器栈、运行调度与回放，并按 [充电优化插件开发指南](../guides/charging-plugin-guide.md) 与 [示例插件](../../examples/charging_plugin/README.md) 写出通过官方一致性套件的充电优化算法。
- 根目录 `README.md` 升级为最终交付版，清理了早期占位文案，并同步全部实测验收数字与常用命令。

## 验收证据

- 示例插件与静态/契约检查：
  - `uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`、`uv run pyright examples/charging_plugin`：全部 0 错误。
  - `uv run python contracts/generate.py --check`：`55 generated files are up to date`。
  - `uv run pytest examples/charging_plugin/tests -v`：`2 passed`。
  - `pnpm format:check`、`pnpm lint`、`pnpm typecheck`、`pnpm build`：全部通过。
- 全仓自动化测试与覆盖率（与 `infra/scripts/test.sh` 同一环境与参数）：
  - Python 全量测试（含容器栈、数据库迁移 `0006`、16 项冒烟、不变量与全量 API/策略/批量评估/性能/部署测试）：`2208 passed, 1 skipped`（Windows 跳过 1 项 POSIX 文件权限位测试，Linux 容器内已验证通过），分支覆盖率 **`95.64%`**（门槛 `95.0%`）。
  - 前端单元测试与覆盖率（`pnpm --dir web test:coverage`，`maxWorkers: 4`）：`22 files / 105 passed`（语句 `95.22%` / 分支 `85.08%` / 函数 `93.75%` / 行 `96.01%`，满足 `90% / 85% / 90% / 90%` 门槛）。
  - 前端 Playwright 端到端测试（`pnpm --dir web test:e2e`）：`19 passed (53.4s)`，含 60 倍速 480 分钟整班 10 车三维回放实测 `60.20 FPS`、`0` 次 `> 50 ms` 长任务。
- CI KPI 回归门禁（`uv run python -m portev.batch_eval.gate --workers 2`）：`passed: true`，`violations: []`，`rolling_heuristic` 30 场景总准时率 `90.167%`（压力场景 `80.75%`）、余量违规 `0`、重排时延 P95 `5.758 ms`。
- 离线交付包校验（`bash infra/scripts/offline-verify.sh dist/offline-bundle`）：`PASS`（4 份镜像归档、`manifest.json`、`compose.prod.yaml`、`openapi.json` SHA-256 校验全通过）。
- 全目标 KPI 验收与性能/稳定性验证（已存本地忽略目录 `reports/acceptance/` 与 `reports/performance/`）：7/7 自动化目标 `PASS`，`KPI-08` 诚实标为 `PENDING_HUMAN_TRIAL`。
