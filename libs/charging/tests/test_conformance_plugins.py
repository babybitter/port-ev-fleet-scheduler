"""Conformance tests and hand-calculated validation for built-in charging plugins."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from portev.charging import (
    ChargingOptimizer,
    HeuristicChargingOptimizer,
    MilpPulpChargingOptimizer,
    OrtoolsLinearSolver,
    assert_optimizer_conformance,
    create,
    validate_plan,
)
from portev.contracts import ChargingProblem

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_PROBLEM = ROOT / "contracts" / "examples" / "charging-problem.v1.json"


@pytest.mark.parametrize(
    "optimizer_cls",
    [HeuristicChargingOptimizer, MilpPulpChargingOptimizer],
    ids=["heuristic", "milp_pulp"],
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
    assert h_plan.status == "optimal"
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
        assert plan.status == "optimal"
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
        assert plan.status == "optimal"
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
    for algo in ("heuristic", "milp_pulp"):
        infeas = create(algo).solve(
            no_chargers, no_chargers.options, deadline_ts=time.perf_counter() + 2.0
        )
        assert infeas.status == "infeasible"
        assert infeas.sessions == []
        assert infeas.rejected[0].reason == "energy_infeasible"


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
