"""Conformance tests and hand-calculated validation for built-in charging plugins."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest

from portev.charging import (
    ChargingOptimizer,
    CpsatChargingOptimizer,
    HeuristicChargingOptimizer,
    MilpPulpChargingOptimizer,
    OrtoolsLinearSolver,
    assert_optimizer_conformance,
    conformance_scenarios,
    create,
    solve_with_fallback,
    validate_plan,
)
from portev.charging.benchmark import (
    DEFAULT_SCALE_POINTS,
    format_benchmark_markdown,
    make_synthetic_problem,
    run_scale_benchmark,
)
from portev.contracts import ChargingPlan, ChargingProblem

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_PROBLEM = ROOT / "contracts" / "examples" / "charging-problem.v1.json"


@pytest.mark.parametrize(
    "optimizer_cls",
    [HeuristicChargingOptimizer, MilpPulpChargingOptimizer, CpsatChargingOptimizer],
    ids=["heuristic", "milp_pulp", "cpsat"],
)
def test_builtin_plugins_pass_full_conformance_suite(
    optimizer_cls: type[ChargingOptimizer],
) -> None:
    results = assert_optimizer_conformance(optimizer_cls)
    assert len(results["standard"].sessions) == 2
    assert len(results["tight_capacity"].sessions) == 2
    assert results["tight_capacity"].rejected[0].reason == "no_capacity"


def test_hand_calculated_small_example_and_tariff_optimization() -> None:
    # Single vehicle needs 30 kWh (30 min @ 60 kW) in [0, 120];
    # Peak tariff [0, 60) costs 1.2/kWh -> 36.0; Valley tariff [60, 120) costs 0.4/kWh -> 12.0.
    problem = ChargingProblem.model_validate(
        {
            "request_id": "HAND-TOU",
            "scenario_id": "S-HAND",
            "horizon": {"start_min": 0.0, "end_min": 120.0, "slot_min": 5.0},
            "vehicles": [
                {
                    "vehicle_id": "V1",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 30.0,
                    "need_by_min": 120.0,
                    "quality_status": "valid",
                }
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 120.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {"station_id": "ST1", "max_power_kw": 120.0, "base_load_kw": []},
            "tariff": [
                {"start_min": 0.0, "end_min": 60.0, "price_per_kwh": 1.2, "period_type": "peak"},
                {
                    "start_min": 60.0,
                    "end_min": 120.0,
                    "price_per_kwh": 0.4,
                    "period_type": "valley",
                },
            ],
            "options": {
                "algorithm": "auto",
                "time_limit_ms": 2000,
                "seed": 42,
                "plugin_options": {},
                "weights": {
                    "tardiness": 1.0,
                    "queue_wait": 0.01,
                    "energy_cost": 1.0,
                    "peak_power": 0.05,
                    "plan_deviation": 0.0,
                },
            },
        }
    )

    h_plan = create("heuristic").solve(
        problem, problem.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert h_plan.status == "feasible"
    assert len(h_plan.sessions) == 1
    assert h_plan.sessions[0].start_min == pytest.approx(0.0)
    assert h_plan.sessions[0].end_min == pytest.approx(30.0)
    assert h_plan.sessions[0].energy_kwh == pytest.approx(30.0)
    assert h_plan.sessions[0].soc_after_pct == pytest.approx(50.0)
    assert h_plan.metrics.energy_cost == pytest.approx(36.0)
    assert validate_plan(problem, h_plan).valid is True

    m_plan = create("milp_pulp").solve(
        problem, problem.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert m_plan.status == "optimal"
    assert len(m_plan.sessions) == 1
    assert m_plan.sessions[0].start_min >= 60.0
    assert m_plan.sessions[0].end_min <= 120.0
    assert m_plan.sessions[0].energy_kwh == pytest.approx(30.0)
    assert m_plan.metrics.energy_cost == pytest.approx(12.0)
    assert m_plan.metrics.energy_cost < h_plan.metrics.energy_cost
    assert validate_plan(problem, m_plan).valid is True

    # A 30 minute charge can miss entire periods, span a short middle one,
    # and end exactly on a boundary. Constrain the start for hand verification.
    for start, expected in [(0, 30.0), (30, 20.0), (45, 15.0), (90, 60.0)]:
        raw = problem.model_dump()
        raw["vehicles"][0].update(free_from_min=start, free_to_min=start + 30)
        middle = (0.25, 0.75) if start == 30 else (0.5, 0.5)
        raw["tariff"] = [
            {"start_min": a, "end_min": b, "price_per_kwh": price, "period_type": "flat"}
            for a, b, price in [(0, 40, 1), (40, 50, middle[0]), (50, 90, middle[1]), (90, 120, 2)]
        ]
        case = ChargingProblem.model_validate(raw)
        plan = create("cpsat").solve(case, case.options, deadline_ts=time.perf_counter() + 2)
        assert len(plan.sessions) == 1
        assert validate_plan(case, plan).valid
        assert plan.metrics.energy_cost == pytest.approx(expected)
        assert plan.status == "optimal" and plan.solver is not None
        assert plan.solver.objective == pytest.approx(expected)
        assert plan.solver.best_bound == plan.solver.objective
        assert plan.solver.gap == 0


def test_throttled_site_limit_and_contract_example_solve_cleanly() -> None:
    # Base load leaves 45 kW headroom on a 60 kW charger: plugins must throttle safely.
    throttled = ChargingProblem.model_validate(
        {
            "request_id": "THROTTLE-1",
            "scenario_id": "S-THR",
            "horizon": {"start_min": 0.0, "end_min": 120.0, "slot_min": 10.0},
            "vehicles": [
                {
                    "vehicle_id": "V1",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "energy_need_kwh": 45.0,  # 60 min at 45 kW
                    "quality_status": "valid",
                }
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 120.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {
                "station_id": "ST-THR",
                "max_power_kw": 100.0,
                "base_load_kw": [55.0] * 12,
            },
            "tariff": [
                {"start_min": 0.0, "end_min": 120.0, "price_per_kwh": 0.5, "period_type": "flat"}
            ],
            "options": {"algorithm": "auto", "time_limit_ms": 2000, "seed": 7},
        }
    )

    for algo in ("heuristic", "milp_pulp"):
        plan = create(algo).solve(
            throttled, throttled.options, deadline_ts=time.perf_counter() + 2.0
        )
        assert plan.status == ("feasible" if algo == "heuristic" else "optimal")
        assert len(plan.sessions) == 1
        assert plan.metrics.peak_power_kw <= 45.001
        assert validate_plan(throttled, plan).valid is True

    # Official JSON example under contracts/examples/charging-problem.v1.json.
    example_problem = ChargingProblem.model_validate(
        json.loads(EXAMPLE_PROBLEM.read_text(encoding="utf-8"))
    )
    for algo in ("heuristic", "milp_pulp"):
        plan = create(algo).solve(
            example_problem, example_problem.options, deadline_ts=time.perf_counter() + 2.0
        )
        assert plan.status == ("feasible" if algo == "heuristic" else "optimal")
        assert len(plan.sessions) == 1
        assert plan.sessions[0].charger_id == "S003-C02"
        assert plan.sessions[0].energy_kwh == pytest.approx(69.7)
        assert plan.metrics.energy_cost == pytest.approx(41.82)
        assert validate_plan(example_problem, plan).valid is True


def test_plugins_cover_highs_infeasible_edge_cases_and_tariffs() -> None:
    # Covers solver_engine='highs', horizon_exceeded, energy_need > target_soc, zero need,
    # explicit heuristic options, and multi-period tariff span cost calculation.
    edge_problem = ChargingProblem.model_validate(
        {
            "request_id": "EDGE-1",
            "scenario_id": "S-EDGE",
            "horizon": {"start_min": 50.0, "end_min": 170.0, "slot_min": 30.0},
            "vehicles": [
                {
                    "vehicle_id": "V-EXPIRED",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 40.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-OVER-TARGET",
                    "node_id": "N00",
                    "free_from_min": 50.0,
                    "free_to_min": 170.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 70.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.0,
                    "energy_need_kwh": 50.0,  # exceeds max 10 kWh up to 80% target
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-FULL",
                    "node_id": "N00",
                    "free_from_min": 50.0,
                    "free_to_min": 170.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 90.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-SPAN-TARIFF",
                    "node_id": "N00",
                    "free_from_min": 80.0,
                    "free_to_min": 170.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 40.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 70.0,  # target requires 30 kWh when energy_need_kwh omitted
                    "empty_kwh_per_km": 2.0,
                    "quality_status": "valid",
                },
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 50.0,
                    "available_to_min": 170.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {"station_id": "ST-E", "max_power_kw": 120.0, "base_load_kw": []},
            "tariff": [
                {"start_min": 50.0, "end_min": 95.0, "price_per_kwh": 1.0, "period_type": "peak"},
                {
                    "start_min": 95.0,
                    "end_min": 170.0,
                    "price_per_kwh": 0.5,
                    "period_type": "valley",
                },
            ],
            "options": {
                "algorithm": "milp_pulp",
                "time_limit_ms": 2000,
                "seed": 11,
                "plugin_options": {"solver_engine": "highs", "relative_gap": 0.01},
            },
        }
    )

    m_plan = create("milp_pulp").solve(
        edge_problem, edge_problem.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert m_plan.status == "feasible"
    assert m_plan.solver is not None and m_plan.solver.engine == "highs"
    assert len(m_plan.sessions) == 1
    assert m_plan.sessions[0].vehicle_id == "V-SPAN-TARIFF"
    assert validate_plan(edge_problem, m_plan).valid is True

    h_opts = edge_problem.options.model_copy(
        update={
            "algorithm": "heuristic",
            "plugin_options": {"respect_need_by": False, "allow_throttled_rate": False},
        }
    )
    h_plan = create("heuristic").solve(edge_problem, h_opts, deadline_ts=time.perf_counter() + 2.0)
    assert h_plan.status == "feasible"
    assert len(h_plan.sessions) == 1
    # 80..95 @ 1.0 (15 kWh * 1.0 = 15) + 95..110 @ 0.5 (15 kWh * 0.5 = 7.5) = 22.5
    assert h_plan.metrics.energy_cost == pytest.approx(22.5)
    assert validate_plan(edge_problem, h_plan).valid is True

    # Empty / impossible charger sets produce clean infeasible status without crashing.
    no_chargers = edge_problem.model_copy(
        update={
            "chargers": [],
            "vehicles": [edge_problem.vehicles[3]],
        }
    )
    for algo in ("heuristic", "milp_pulp", "cpsat"):
        infeas = create(algo).solve(
            no_chargers, no_chargers.options, deadline_ts=time.perf_counter() + 2.0
        )
        assert infeas.status == "infeasible"
        assert infeas.sessions == []
        assert infeas.rejected[0].reason == "energy_infeasible"

    # CP-SAT solves the hand-calculated TOU problem to optimal valley cost (12.0).
    tou_prob = ChargingProblem.model_validate(
        {
            "request_id": "HAND-TOU-CPSAT",
            "scenario_id": "S-HAND",
            "horizon": {"start_min": 0.0, "end_min": 120.0, "slot_min": 5.0},
            "vehicles": [
                {
                    "vehicle_id": "V1",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 30.0,
                    "need_by_min": 120.0,
                    "quality_status": "valid",
                }
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 120.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {"station_id": "ST1", "max_power_kw": 120.0, "base_load_kw": []},
            "tariff": [
                {"start_min": 0.0, "end_min": 60.0, "price_per_kwh": 1.2, "period_type": "peak"},
                {
                    "start_min": 60.0,
                    "end_min": 120.0,
                    "price_per_kwh": 0.4,
                    "period_type": "valley",
                },
            ],
            "options": {
                "algorithm": "cpsat",
                "time_limit_ms": 2000,
                "seed": 42,
                "plugin_options": {},
                "weights": {
                    "tardiness": 1.0,
                    "queue_wait": 0.01,
                    "energy_cost": 1.0,
                    "peak_power": 0.05,
                    "plan_deviation": 0.0,
                },
            },
        }
    )
    c_plan = create("cpsat").solve(
        tou_prob, tou_prob.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert c_plan.status == "optimal"
    assert c_plan.metrics.energy_cost == pytest.approx(12.0)
    assert validate_plan(tou_prob, c_plan).valid is True

    # Also cover cpsat single-period tariff, base load, bookings, outages, and edge rejections.
    multi_prob = ChargingProblem.model_validate(
        {
            "request_id": "CPSAT-MULTI",
            "scenario_id": "S-MULTI",
            "horizon": {"start_min": 0.0, "end_min": 120.0, "slot_min": 5.0},
            "vehicles": [
                {
                    "vehicle_id": "V-OK",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 30.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 30.0,
                    "need_by_min": 120.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-BAD-Q",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 30.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "quality_status": "soc_outlier",
                },
                {
                    "vehicle_id": "V-EXPIRED",
                    "node_id": "N00",
                    "free_from_min": 115.0,
                    "free_to_min": 115.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 30.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-INFEAS",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 70.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "energy_need_kwh": 50.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-ZERO",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 120.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 90.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "energy_need_kwh": 0.0,
                    "quality_status": "valid",
                },
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 120.0,
                    "outages": [{"start_min": 0.0, "end_min": 20.0}],
                    "bookings": [{"vehicle_id": "OTHER", "start_min": 20.0, "end_min": 35.0}],
                }
            ],
            "station": {"station_id": "ST-B", "max_power_kw": 80.0, "base_load_kw": [10.0]},
            "tariff": [
                {
                    "start_min": 0.0,
                    "end_min": 120.0,
                    "price_per_kwh": 0.5,
                    "period_type": "flat",
                }
            ],
            "options": {
                "algorithm": "cpsat",
                "time_limit_ms": 2000,
                "seed": 42,
                "plugin_options": {"num_workers": 1, "relative_gap_limit": 0.0},
            },
        }
    )
    c_multi = create("cpsat").solve(
        multi_prob, multi_prob.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert c_multi.status == "feasible"
    assert validate_plan(multi_prob, c_multi).valid is True
    assert {r.vehicle_id for r in c_multi.rejected} == {
        "V-BAD-Q",
        "V-EXPIRED",
        "V-INFEAS",
    }
    # All zero-need returns optimal empty plan cleanly.
    only_zero = multi_prob.model_copy(
        update={"vehicles": [v for v in multi_prob.vehicles if v.vehicle_id == "V-ZERO"]}
    )
    c_zero = create("cpsat").solve(
        only_zero, only_zero.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert c_zero.status == "optimal" and c_zero.sessions == []
    # Expired deadline returns timeout plan cleanly.
    c_exp = create("cpsat").solve(
        multi_prob, multi_prob.options, deadline_ts=time.perf_counter() - 1.0
    )
    assert c_exp.status == "timeout"


def test_ortools_linear_solver_covers_maximize_integer_and_infeasible_statuses() -> None:
    import pulp

    solver = OrtoolsLinearSolver(engine="highs", time_limit_ms=500)
    assert solver.available() is True

    # Maximization with integer + equality + >= constraints.
    lp_max = pulp.LpProblem("max_int", pulp.LpMaximize)
    x = lp_max.add_variable("x", 0, 5, "Integer")
    y = lp_max.add_variable("y", 0, 5, "Continuous")
    lp_max.setObjective(3 * x + 2 * y)
    lp_max.addConstraint(x + y == 6, name="sum_eq")
    lp_max.addConstraint(y >= 1, name="y_lb")
    stats = lp_max.solve(solver)
    assert stats.status == pulp.LpSolveStatus.Optimal
    assert solver.objective_value == pytest.approx(17.0)

    # Infeasible LP.
    lp_inf = pulp.LpProblem("infeas", pulp.LpMinimize)
    u = lp_inf.add_variable("u", 0, 1, "Continuous")
    lp_inf.setObjective(u)
    lp_inf.addConstraint(u >= 2, name="impossible")
    stats_inf = lp_inf.solve(solver)
    assert stats_inf.status == pulp.LpSolveStatus.Infeasible

    bad_solver = OrtoolsLinearSolver(engine="bad_backend")
    assert bad_solver.available() is False
    with pytest.raises(pulp.PulpSolverError):
        bad_solver.actualSolve(lp_inf)


def test_scale_benchmark_and_auto_fallback_chain_on_heavy_scale() -> None:
    small, _baseline, _medium, heavy = DEFAULT_SCALE_POINTS
    rows = run_scale_benchmark(
        points=(small,), algorithms=("heuristic", "cpsat"), time_limit_ms=1000
    )
    assert len(rows) == 2
    assert all(row.valid for row in rows)
    md = format_benchmark_markdown(rows)
    assert "`cpsat`" in md and "PASS" in md

    # On heavy scale (20x5x96) under a 2000ms budget, auto falls back from milp_pulp cleanly.
    heavy_base = make_synthetic_problem(heavy)
    heavy_prob = heavy_base.model_copy(
        update={
            "options": heavy_base.options.model_copy(
                update={"algorithm": "auto", "time_limit_ms": 2000}
            )
        }
    )
    plan = solve_with_fallback(heavy_prob, algorithm="auto")
    assert plan.status == "fallback"
    assert plan.algorithm.fallback_from == "milp_pulp"
    assert plan.algorithm.name in {"cpsat", "heuristic"}
    assert len(plan.sessions) > 0
    assert validate_plan(heavy_prob, plan).valid is True

    tight_cpsat_prob = heavy_base.model_copy(
        update={
            "options": heavy_base.options.model_copy(
                update={"algorithm": "cpsat", "time_limit_ms": 150}
            )
        }
    )
    plan_h = solve_with_fallback(
        tight_cpsat_prob, algorithm="cpsat", fallback_chain=("cpsat", "heuristic")
    )
    assert plan_h.algorithm.name in {"cpsat", "heuristic"}
    assert len(plan_h.sessions) > 0
    assert validate_plan(tight_cpsat_prob, plan_h).valid is True


def test_cpsat_to_heuristic_fallback_deterministic(monkeypatch: pytest.MonkeyPatch) -> None:
    from ortools.sat.python import cp_model

    small, _baseline, _medium, _heavy = DEFAULT_SCALE_POINTS
    base = make_synthetic_problem(small)
    prob = base.model_copy(
        update={
            "options": base.options.model_copy(update={"algorithm": "cpsat", "time_limit_ms": 200})
        }
    )
    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, m, *a, **k: cp_model.UNKNOWN)
    plan = solve_with_fallback(prob, algorithm="cpsat", fallback_chain=("cpsat", "heuristic"))
    assert plan.status == "fallback"
    assert plan.algorithm.name == "heuristic"
    assert plan.algorithm.fallback_from == "cpsat"
    assert len(plan.sessions) == small.vehicles
    assert validate_plan(prob, plan).valid is True


def test_charging_edge_branches_for_cpsat_and_milp(monkeypatch: pytest.MonkeyPatch) -> None:
    from ortools.sat.python import cp_model

    from portev.charging.cpsat import _normalized_tariff_periods

    prob = ChargingProblem.model_validate(
        {
            "request_id": "EDGE-CPSAT",
            "scenario_id": "S-E",
            "horizon": {"start_min": 0.0, "end_min": 90.0, "slot_min": 15.0},
            "vehicles": [
                {
                    "vehicle_id": "V1",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 90.0,
                    "battery_capacity_kwh": 100.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.0,
                    "energy_need_kwh": 20.0,
                    "need_by_min": 90.0,
                    "quality_status": "valid",
                }
            ],
            "chargers": [
                {
                    "charger_id": "C1",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 90.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {"station_id": "ST1", "max_power_kw": 120.0, "base_load_kw": []},
            "tariff": [],
            "options": {"algorithm": "cpsat", "time_limit_ms": 1000, "seed": 1},
        }
    )
    assert _normalized_tariff_periods(prob) == [(0, 900, 0.0)]

    opt: Any = create("cpsat")
    v0, c0 = prob.vehicles[0], prob.chargers[0]
    assert opt._candidate_rates(prob, v0, c0, 0.0, 90.0, [(0.0, 90.0)]) == [60.0]
    tight = prob.model_copy(
        update={"station": prob.station.model_copy(update={"max_power_kw": 40.0})}
    )
    assert opt._candidate_rates(tight, v0, c0, 0.0, 90.0, [(0.0, 90.0)]) == [40.0]
    blocked = prob.model_copy(
        update={
            "station": prob.station.model_copy(
                update={"max_power_kw": 10.0, "base_load_kw": [20.0] * 6}
            )
        }
    )
    assert opt._candidate_rates(blocked, v0, c0, 0.0, 90.0, [(0.0, 90.0)]) == []

    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, m, *a, **k: cp_model.INFEASIBLE)
    inf_plan = opt.solve(prob, prob.options, deadline_ts=time.perf_counter() + 2.0)
    assert inf_plan.status == "infeasible"
    assert inf_plan.rejected[0].reason == "no_capacity"

    import pulp

    from portev.charging.milp_pulp import OrtoolsLinearSolver

    lp_unb = pulp.LpProblem("unb", pulp.LpMaximize)
    u = lp_unb.add_variable("u", 0, None, "Continuous")
    lp_unb.setObjective(u)
    unb_stats = lp_unb.solve(OrtoolsLinearSolver(engine="highs", time_limit_ms=500))
    assert unb_stats.status == pulp.LpSolveStatus.Unbounded

    from portev.charging.milp_pulp import OrtoolsLinearSolver

    zero_ms_solver = OrtoolsLinearSolver(engine="highs", time_limit_ms=0)
    tiny_prob = prob.model_copy(
        update={
            "options": prob.options.model_copy(
                update={"algorithm": "milp_pulp", "plugin_options": {"solver_engine": "highs"}}
            )
        }
    )
    monkeypatch.setattr(
        "portev.charging.milp_pulp.OrtoolsLinearSolver",
        lambda **kw: zero_ms_solver,
    )
    m_to = create("milp_pulp").solve(
        tiny_prob, tiny_prob.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert m_to.status == "timeout"

    # Cover solve_with_fallback on raising primary and valid-infeasible secondary.
    from portev.charging.registry import ChargingRegistry

    class _RaisingPlugin:
        name = "raising_p"
        version = "0.1"
        capabilities = frozenset()
        options_schema: ClassVar[dict[str, Any]] = {
            "type": "object",
            "additionalProperties": False,
        }

        def __init__(self, config: dict[str, Any] | None = None) -> None:
            pass

        def solve(
            self, problem: ChargingProblem, options: Any, *, deadline_ts: float
        ) -> ChargingPlan:
            raise RuntimeError("boom")

    class _ValidInfeasPlugin:
        name = "valid_infeas"
        version = "0.1"
        capabilities = frozenset()
        options_schema: ClassVar[dict[str, Any]] = {
            "type": "object",
            "additionalProperties": False,
        }

        def __init__(self, config: dict[str, Any] | None = None) -> None:
            pass

        def solve(
            self, problem: ChargingProblem, options: Any, *, deadline_ts: float
        ) -> ChargingPlan:
            from portev.contracts.generated.charging_plan_v1 import (
                Algorithm,
                Metrics,
                Rejection,
            )

            return ChargingPlan(
                request_id=problem.request_id,
                status="infeasible",
                algorithm=Algorithm(name=self.name, version="0.1", config_hash="0"),
                solver=None,
                sessions=[],
                rejected=[
                    Rejection(vehicle_id=v.vehicle_id, reason="no_capacity")
                    for v in problem.vehicles
                ],
                station_load=[],
                metrics=Metrics(
                    total_energy_kwh=0.0,
                    energy_cost=0.0,
                    peak_power_kw=0.0,
                    total_wait_min=0.0,
                    reserve_violations=0,
                ),
            )

    fb_reg = ChargingRegistry(discover_entry_points=False)
    fb_reg.register(_RaisingPlugin)
    fb_reg.register(_ValidInfeasPlugin)
    fb_plan = solve_with_fallback(
        prob, algorithm="raising_p", registry=fb_reg, fallback_chain=("raising_p", "valid_infeas")
    )
    assert fb_plan.status == "infeasible" and fb_plan.algorithm.fallback_from == "raising_p"


def test_nonzero_bound_gap_does_not_claim_optimality(monkeypatch: pytest.MonkeyPatch) -> None:
    from ortools.sat.python import cp_model

    problem = conformance_scenarios()["standard"]
    # CP-SAT may return OPTIMAL after meeting its configured relative tolerance.
    monkeypatch.setattr(
        cp_model.CpSolver, "BestObjectiveBound", lambda self: self.ObjectiveValue() - 1
    )
    plan = create("cpsat").solve(problem, problem.options, deadline_ts=time.perf_counter() + 4)
    assert plan.sessions and validate_plan(problem, plan).valid
    assert plan.status == "feasible" and plan.solver is not None
    assert plan.solver.status == "FEASIBLE" and plan.solver.gap and plan.solver.gap > 0
