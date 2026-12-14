# 0029. 充电优化插件架构、MILP 求解适配与充电 REST 接口

- **状态**：已采纳
- **日期**：2026-12-14

## 问题

系统需要落地可插拔的充电调度子系统，同时涵盖三项工程需求：

1. 建立 `ChargingOptimizer`、`ProblemSource`、`PlanSink` 三个协议、基于注册表/工厂与 entry points 的插件装载、JSON Schema 选项校验、跨插件共享物理指标口径，以及统一的一键一致性测试套件；
2. 提供最早可用桩启发式 `heuristic` 与基于 Opti-VGI 移植修正的 `milp_pulp`（加入分时电价、站点最大功率与基础负荷上限、停运/已预约窗口避让、目标 SOC 上限约束及严格求解状态检查）；
3. 暴露 `/api/v1/charging/optimize`、`/api/v1/charging/jobs/{job_id}`、`/api/v1/charging/algorithms` 与 `/api/v1/charging/validate`，支持时限控制、超时直接返回 `timeout` 状态而不挂起，以及超阈值或显式请求的 `202` 异步作业模式。

同时在工程验证中发现两个具体环境冲突需要明确抉择：

- 仓库锁定的 `pulp==4.3.1` 移除了旧版捆绑的 `PULP_CBC_CMD`，而 Windows 下 `pytest` 测试进程加载 OR-Tools 旧版 SWIG `ortools.linear_solver.pywraplp` 会在模块导入期触发访问违例崩溃；
- FastAPI 在生成 OpenAPI 文档时，`charging_plan_v1.Session` 与认证会话契约 `session_v1.Session` 同名，导致认证路由在 OpenAPI 中被重命名为带模块前缀的长名。

## 选择

1. **核心协议、校验与内置插件（`libs/charging`）**：
   - 将 `ChargingOptimizer`（`options_schema: ClassVar[dict[str, Any]]`）、`ProblemSource` 与 `PlanSink` 定义为运行时可检协议，提供 `StaticProblemSource` 与 `RecordingPlanSink` 参考实现，并通过 `ChargingRegistry`（支持 `importlib.metadata.entry_points(group="portev.charging_optimizers")` 与 `jsonschema` 选项校验）以及 `DEFAULT_FALLBACK_CHAIN = ("milp_pulp", "cpsat", "heuristic")` 管理插件生命周期与回退链；
   - 独立硬约束校验器 `validate_plan` 核对车辆空闲窗、故障数据拒排、充电桩状态/停运/已预约窗口避让、同桩互斥、额定功率与目标 SOC 上限、备用余量下限以及全断点瞬时站点总功率（计划会话 + `base_load_kw` + 已预约占桩功率 <= `station.max_power_kw`）；
   - `heuristic` 实现确定性最早完工贪心调度（站内余量受限时自动尝试降功率档位）；`milp_pulp` 保留 Opti-VGI Apache-2.0 版权与源码溯源注释，实现时段连续区间的 PuLP MILP 建模（分时电价成本 + 等待/逾期/峰值加权），并通过内存级 `OrtoolsLinearSolver(pulp.LpSolver_API)` 接入 OR-Tools 现代 pybind11 `ortools.math_opt.python.mathopt`（默认 `GSCIP`，可选 `HIGHS`），完全避免外部二进制依赖、临时日志落盘与 Windows SWIG `pywraplp` 导入崩溃；
   - 提供可复用一致性套件 `assert_optimizer_conformance`，在示例插件及全部内置插件上校验零硬约束违规、同种子可复现性、过期 `deadline_ts` 快速返回 `timeout`、共享 `Metrics` 结构一致性以及 `ProblemSource -> ChargingOptimizer -> PlanSink` 流水线。

2. **充电 REST 接口与 OpenAPI 兼容性（`apps/api/src/portev/api/charging.py`）**：
   - 通过 `Depends(get_optimizer)` 从 `app.state.charging_registry`、`charging_algorithm`、`charging_config` 解析插件并叠加请求级配置；
   - 同步请求受 `body.options.time_limit_ms` 约束并在 AnyIO 工作线程 + `anyio.move_on_after(budget_s + 0.05)` 内执行，超时直接返回 `ChargingPlan(status="timeout")` 而不挂起；返回可行解前经 `validate_plan` 强制复核；当 `async_mode=true` 或 `time_limit_ms > settings.charging_sync_limit_ms`（默认 `5000` ms）时转交 `ChargingJobStore` 线程池排队并立即返回 `202 Accepted` 及作业号；
   - 为 OpenAPI 输出层定义字段完全等价的 `ChargingPlanSession` 与 `ChargingPlanOutput`，消除与 `session_v1.Session` 的 Schema 名称冲突；为 `GET /charging/jobs/{job_id}` 显式声明 `422` 响应以维持 API 统一 `ErrorResponse` 契约，并同步更新 `contracts/openapi/openapi.json` 及前端 `openapi.ts`。

## 影响与验证

- `libs/charging` 通过全量 `ruff`、`pyright` 及一致性测试；在 10 车 × 3 桩 × 48 时隙基准与 `contracts/examples/charging-problem.v1.json` / 手算分时电价算例上，`milp_pulp`（`GSCIP` 与 `HIGHS`）在数百毫秒内收敛且电费严格优于贪心 `heuristic`，受限场景自动降功率满足站点上限。
- 新增 `apps/api/tests/test_charging_routes.py` 并更新 `contracts/openapi/openapi.json`、`web/src/shared/api/generated/openapi.ts` 与 `web/src/shared/api/contracts.test.ts`；通过完整容器栈 `bash infra/scripts/test.sh` 完成全套构建与测试：Python `2171 passed, 1 skipped`（分支覆盖率 `96.63%`）、前端单元测试 `31 passed`、Playwright 端到端 `11 passed`。
