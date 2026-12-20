# 充电优化插件开发指南（30 分钟上手）

本系统采用“**协议 + 注册表 + 工厂 + Entry Points + 独立硬约束校验器**”实现充电优化算法的无缝插拔（详见 [ADR 0029](../adr/0029-charging-plugins-and-rest-api.md) 与 [ADR 0030](../adr/0030-cpsat-charging-joint-and-cpsat-rolling.md)）。本指南带你在 10 分钟内写出一个完整的外部充电优化插件并通过官方一致性测试套件。

仓库已内置一个完整可运行的独立示例插件包：[`examples/charging_plugin/`](../../examples/charging_plugin/README.md)（最早截止优先 EDF 插件 `example_edf`）。

## 1. 核心协议（`portev.charging.protocols`）

每个充电优化插件必须满足 `ChargingOptimizer` 协议：

```python
@runtime_checkable
class ChargingOptimizer(Protocol):
    name: str                                              # 唯一算法名（小写字母/数字/下划线）
    version: str                                           # 语义化版本号，例如 "1.0.0"
    capabilities: frozenset[str]                           # 能力标签集合，如 {"earliest_available", "tariff"}
    options_schema: ClassVar[dict[str, Any]]               # JSON Schema（校验 plugin_options 与 config）

    def __init__(self, config: dict[str, Any] | None = None) -> None: ...

    def solve(
        self,
        problem: ChargingProblem,
        options: SolveOptions,
        *,
        deadline_ts: float,
    ) -> ChargingPlan: ...
```

配套的两个边界协议：

- `ProblemSource.build(run_id, at_min) -> ChargingProblem`：从运行状态装配自包含充电问题；
- `PlanSink.submit(plan, run_id) -> list[ReservationId]`：提交已通过校验的充电计划。

## 2. 必须遵守的四条硬规则

1. **硬约束零违规**：
   - 禁止为 `quality_status != "valid"` 的车辆安排充电；
   - 禁止使用 `status != "available"` 的充电桩或落入 `outages` / `available_from_min..available_to_min` 之外的时段；
   - 同一充电桩的会话不得与既有 `bookings` 或本计划其他会话重叠；
   - 任意时刻充电站总功率（计划会话 + 既有预约 + `base_load_kw`）不得超过 `station.max_power_kw`；
   - 每辆车充入电量不得超过电池可用上限且满足 `soc_after_pct >= reserve_soc_pct`。
2. **尊重截止时间（`deadline_ts`）**：以 `time.perf_counter()` 对比 `deadline_ts`；若已超时，必须立即返回 `status="timeout"` 的合法 `ChargingPlan`，不得挂起或抛未捕获异常。
3. **统一指标口径**：使用 `portev.charging.metrics.compute_plan_metrics(problem, sessions, station_load=...)` 计算计划指标，确保所有插件输出结构完全一致。
4. **同种子确定性与独立复核**：相同输入与 `options.seed` 下两次求解必须输出完全一致的 `status`、`sessions`、`rejected` 与 `metrics`；所有输出在返回给用户前都会经独立校验器 `validate_plan(problem, plan)` 复核。

## 3. 最小可运行插件实现

完整源码见 [`examples/charging_plugin/src/portev_edf_plugin/plugin.py`](../../examples/charging_plugin/src/portev_edf_plugin/plugin.py)：

```python
from typing import Any, ClassVar
from portev.charging.heuristic import HeuristicChargingOptimizer
from portev.charging.protocols import SolveOptions
from portev.contracts import ChargingPlan, ChargingProblem


class EarliestDeadlineFirstOptimizer(HeuristicChargingOptimizer):
    """Orders charging sessions by earliest vehicle ``need_by_min`` (EDF)."""

    name = "example_edf"
    version = "1.0.0"
    capabilities = frozenset(
        {"earliest_available", "edf_priority", "site_power_limit", "outages", "bookings", "reserve_safety"}
    )
    options_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "respect_need_by": {"type": "boolean", "default": True},
            "allow_throttled_rate": {"type": "boolean", "default": True},
        },
    }

    def solve(
        self,
        problem: ChargingProblem,
        options: SolveOptions,
        *,
        deadline_ts: float,
    ) -> ChargingPlan:
        ordered_vehicles = sorted(
            problem.vehicles,
            key=lambda v: (
                float(v.need_by_min) if v.need_by_min is not None else float("inf"),
                float(v.free_from_min),
                v.vehicle_id,
            ),
        )
        reordered = problem.model_copy(update={"vehicles": ordered_vehicles})
        return super().solve(reordered, options, deadline_ts=deadline_ts)
```

## 4. 注册与外部包发现（Entry Points）

### 方式 A：进程内显式注册（开发/单测）

```python
from portev.charging import OPTIMIZERS
from portev_edf_plugin import EarliestDeadlineFirstOptimizer

OPTIMIZERS.register(EarliestDeadlineFirstOptimizer)
```

### 方式 B：第三方包自动发现（推荐用于生产/扩展包）

在外部包的 `pyproject.toml` 中声明 `portev.charging_optimizers` entry point：

```toml
[project.entry-points."portev.charging_optimizers"]
example_edf = "portev_edf_plugin.plugin:EarliestDeadlineFirstOptimizer"
```

安装该包后，`ChargingRegistry` 在 `create("example_edf")` 及 `GET /api/v1/charging/algorithms` 中会自动发现并校验其 `options_schema`。

## 5. 回退链与 REST 接入

- **默认回退链**：`DEFAULT_FALLBACK_CHAIN = ("milp_pulp", "cpsat", "heuristic")`。调用 `solve_with_fallback(problem, algorithm="auto", deadline_ts=...)` 时，若主算法超时或未通过独立校验器，会沿回退链自动降级并在输出计划中标注 `fallback_from`。
- **通过 REST 调用**：
  - `GET /api/v1/charging/algorithms` 查看所有已注册插件与 `options_schema`；
  - `POST /api/v1/charging/optimize` 提交 `ChargingProblem`（将 `options.algorithm` 设为插件名即可指定该插件）；
  - `POST /api/v1/charging/validate` 独立校验任意计划。

## 6. 运行官方一致性测试套件

只需 3 行测试代码即可将插件接入官方一致性测试套件（`portev.charging.conformance.assert_optimizer_conformance`）：

```python
from portev.charging.conformance import assert_optimizer_conformance
from portev_edf_plugin import EarliestDeadlineFirstOptimizer


def test_edf_plugin_conformance() -> None:
    plans = assert_optimizer_conformance(EarliestDeadlineFirstOptimizer)
    assert plans["standard"].metrics.reserve_violations == 0
```

在仓库根目录直接运行示例插件的完整一致性测试：

```bash
uv run pytest examples/charging_plugin/tests -v
```

`assert_optimizer_conformance` 自动校验：协议属性、多边界场景（`standard` 与 `tight_capacity`）硬约束零违规、坏质量车辆屏蔽、同种子确定性、统一指标口径、过期 `deadline_ts` 立即返回 `timeout`，以及 `ProblemSource -> ChargingOptimizer -> PlanSink` 全链路贯通。

## 求解状态与比较

启发式插件输出可行方案，不声明最优。CP-SAT 默认相对间隙为 0。对每个电价段按充电区间与时段的交集计费，目标以 10,000 倍缩放。求解器必须证明上下界闭合并满足排充条件才报告最优。目标包含加权等待、逾期和未服务惩罚，不能用其替代实际电费。

自动模式沿用接力链。单次显式求解可用请求头 `X-Charging-Fallback: 1` 启用接力。比较请求逐算法独立发出，记录请求算法、实际算法和 `fallback_from`。只使用通过独立约束检查的最优、可行或回退计划。超时、无解和异常分别展示，返回结构中的占位指标不得用于排名。异步作业属于创建会话，断网未确认结果时避免自动重复提交。
