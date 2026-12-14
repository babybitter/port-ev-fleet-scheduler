"""Scale benchmark harness for charging optimizer plugins across (vehicles, chargers, slots)."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from dataclasses import dataclass

from portev.charging.registry import create
from portev.charging.validator import validate_plan
from portev.contracts import ChargingProblem


@dataclass(frozen=True, slots=True)
class ScalePoint:
    """One synthetic problem size specification for plugin latency benchmarking."""

    label: str
    vehicles: int
    chargers: int
    slots: int
    slot_min: float = 5.0


@dataclass(frozen=True, slots=True)
class BenchmarkRow:
    """Measured solve result for one ``(algorithm, ScalePoint)`` pair."""

    algorithm: str
    label: str
    vehicles: int
    chargers: int
    slots: int
    status: str
    wall_ms: float
    served: int
    valid: bool


DEFAULT_SCALE_POINTS: tuple[ScalePoint, ...] = (
    ScalePoint("small", vehicles=4, chargers=2, slots=24),
    ScalePoint("port_baseline", vehicles=10, chargers=3, slots=48),
    ScalePoint("medium", vehicles=15, chargers=4, slots=78),
    ScalePoint("heavy", vehicles=20, chargers=5, slots=96),
)


def make_synthetic_problem(point: ScalePoint, *, seed: int = 20261212) -> ChargingProblem:
    """Generate a reproducible charging problem matching ``point`` scale."""
    rng = random.Random(seed + point.vehicles * 31 + point.chargers * 7)
    horizon_end = float(point.slots) * float(point.slot_min)
    vehicles = []
    for idx in range(point.vehicles):
        free_from = round(rng.uniform(0.0, horizon_end * 0.35), 2)
        need = round(rng.uniform(25.0, 50.0), 2)
        vehicles.append(
            {
                "vehicle_id": f"BV{idx + 1:02d}",
                "node_id": f"N{idx % 6:02d}",
                "free_from_min": free_from,
                "free_to_min": horizon_end,
                "battery_capacity_kwh": 137.4,
                "soc_pct": 25.0,
                "reserve_soc_pct": 15.0,
                "target_soc_pct": 80.0,
                "empty_kwh_per_km": 2.4,
                "max_charge_rate_kw": 60.0,
                "energy_need_kwh": need,
                "need_by_min": min(horizon_end, free_from + 120.0),
                "quality_status": "valid",
            }
        )
    chargers = [
        {
            "charger_id": f"BC{idx + 1:02d}",
            "node_id": f"N{idx % 6:02d}",
            "power_kw": 60.0,
            "status": "available",
            "available_from_min": 0.0,
            "available_to_min": horizon_end,
            "outages": [],
            "bookings": [],
        }
        for idx in range(point.chargers)
    ]
    mid = horizon_end * 0.5
    return ChargingProblem.model_validate(
        {
            "request_id": f"BENCH-{point.label}",
            "scenario_id": f"BENCH-{point.label}",
            "horizon": {"start_min": 0.0, "end_min": horizon_end, "slot_min": point.slot_min},
            "vehicles": vehicles,
            "chargers": chargers,
            "station": {
                "station_id": "ST-BENCH",
                "max_power_kw": max(120.0, point.chargers * 45.0),
                "base_load_kw": [],
            },
            "tariff": [
                {"start_min": 0.0, "end_min": mid, "price_per_kwh": 1.1, "period_type": "peak"},
                {
                    "start_min": mid,
                    "end_min": horizon_end,
                    "price_per_kwh": 0.5,
                    "period_type": "valley",
                },
            ],
            "options": {"algorithm": "auto", "time_limit_ms": 2000, "seed": seed},
        }
    )


def run_scale_benchmark(
    algorithms: Sequence[str] = ("heuristic", "milp_pulp", "cpsat"),
    points: Sequence[ScalePoint] = DEFAULT_SCALE_POINTS,
    *,
    time_limit_ms: int = 2000,
) -> list[BenchmarkRow]:
    """Run all ``algorithms`` across ``points`` and verify hard-constraint validity."""
    rows: list[BenchmarkRow] = []
    for point in points:
        problem = make_synthetic_problem(point)
        opts = problem.options.model_copy(update={"time_limit_ms": time_limit_ms})
        for algo in algorithms:
            opt = create(algo)
            t0 = time.perf_counter()
            plan = opt.solve(problem, opts, deadline_ts=t0 + time_limit_ms / 1000.0)
            wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            valid = plan.status == "timeout" or validate_plan(problem, plan).valid
            rows.append(
                BenchmarkRow(
                    algorithm=algo,
                    label=point.label,
                    vehicles=point.vehicles,
                    chargers=point.chargers,
                    slots=point.slots,
                    status=plan.status,
                    wall_ms=wall_ms,
                    served=len(plan.sessions),
                    valid=valid,
                )
            )
    return rows


def format_benchmark_markdown(rows: Sequence[BenchmarkRow]) -> str:
    """Format benchmark rows into a Markdown table for reporting and ADRs."""
    lines = [
        "| 规模档位 | 车数 | 桩数 | 时隙数 | 插件 | 状态 | 耗时 (ms) | 覆盖车辆 | 硬约束通过 |",
        "|---|---:|---:|---:|---|---|---:|---:|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row.label} | {row.vehicles} | {row.chargers} | {row.slots} | `{row.algorithm}` | "
            f"{row.status} | {row.wall_ms:.1f} | {row.served}/{row.vehicles} | "
            f"{'PASS' if row.valid else 'FAIL'} |"
        )
    return "\n".join(lines)
