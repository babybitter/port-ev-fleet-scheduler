"""Shared plugin conformance test suite for ``ChargingOptimizer`` implementations."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from portev.charging.metrics import compute_plan_metrics
from portev.charging.protocols import ChargingOptimizer, RecordingPlanSink, StaticProblemSource
from portev.charging.validator import validate_plan
from portev.contracts import ChargingPlan, ChargingProblem


def conformance_scenarios() -> dict[str, ChargingProblem]:
    """Deterministic benchmark/edge scenarios that every plugin must handle safely."""
    base_chargers = [
        {
            "charger_id": "C01",
            "node_id": "N00",
            "power_kw": 60.0,
            "status": "available",
            "available_from_min": 0.0,
            "available_to_min": 240.0,
            "outages": [],
            "bookings": [{"vehicle_id": "BOOKED-V", "start_min": 0.0, "end_min": 30.0}],
        },
        {
            "charger_id": "C02",
            "node_id": "N01",
            "power_kw": 60.0,
            "status": "available",
            "available_from_min": 0.0,
            "available_to_min": 240.0,
            "outages": [{"start_min": 40.0, "end_min": 65.0}],
            "bookings": [],
        },
        {
            "charger_id": "C03",
            "node_id": "N02",
            "power_kw": 60.0,
            "status": "out_of_service",
            "available_from_min": 0.0,
            "available_to_min": 240.0,
            "outages": [],
            "bookings": [],
        },
    ]
    tariff = [
        {"start_min": 0.0, "end_min": 120.0, "price_per_kwh": 1.2, "period_type": "peak"},
        {"start_min": 120.0, "end_min": 240.0, "price_per_kwh": 0.5, "period_type": "valley"},
    ]
    opts = {
        "algorithm": "auto",
        "time_limit_ms": 2000,
        "seed": 20261212,
        "plugin_options": {},
        "max_alternatives": 1,
        "weights": {
            "tardiness": 1.0,
            "queue_wait": 0.2,
            "energy_cost": 0.4,
            "peak_power": 0.05,
            "plan_deviation": 0.0,
        },
    }

    standard = ChargingProblem.model_validate(
        {
            "request_id": "CONF-STD",
            "scenario_id": "S-CONF",
            "horizon": {"start_min": 0.0, "end_min": 240.0, "slot_min": 5.0},
            "vehicles": [
                {
                    "vehicle_id": "V01",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 240.0,
                    "battery_capacity_kwh": 120.0,
                    "soc_pct": 10.0,
                    "reserve_soc_pct": 20.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 30.0,
                    "need_by_min": 200.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V02",
                    "node_id": "N01",
                    "free_from_min": 10.0,
                    "free_to_min": 240.0,
                    "battery_capacity_kwh": 120.0,
                    "soc_pct": 30.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 25.0,
                    "need_by_min": 180.0,
                    "quality_status": "valid",
                },
                {
                    "vehicle_id": "V-BAD-QUALITY",
                    "node_id": "N01",
                    "free_from_min": 0.0,
                    "free_to_min": 240.0,
                    "battery_capacity_kwh": 120.0,
                    "soc_pct": 20.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "max_charge_rate_kw": 60.0,
                    "energy_need_kwh": 20.0,
                    "need_by_min": 120.0,
                    "quality_status": "soc_outlier",
                },
            ],
            "chargers": base_chargers,
            "station": {
                "station_id": "ST-CONF",
                "max_power_kw": 100.0,
                "base_load_kw": [20.0] * 48,
            },
            "tariff": tariff,
            "options": opts,
        }
    )

    tight_capacity = ChargingProblem.model_validate(
        {
            "request_id": "CONF-TIGHT",
            "scenario_id": "S-CONF",
            "horizon": {"start_min": 0.0, "end_min": 100.0, "slot_min": 5.0},
            "vehicles": [
                {
                    "vehicle_id": f"VT{i}",
                    "node_id": "N00",
                    "free_from_min": 0.0,
                    "free_to_min": 100.0,
                    "battery_capacity_kwh": 120.0,
                    "soc_pct": 25.0,
                    "reserve_soc_pct": 15.0,
                    "target_soc_pct": 80.0,
                    "empty_kwh_per_km": 2.4,
                    "energy_need_kwh": 45.0,
                    "quality_status": "valid",
                }
                for i in (1, 2, 3)
            ],
            "chargers": [
                {
                    "charger_id": "C01",
                    "node_id": "N00",
                    "power_kw": 60.0,
                    "status": "available",
                    "available_from_min": 0.0,
                    "available_to_min": 100.0,
                    "outages": [],
                    "bookings": [],
                }
            ],
            "station": {"station_id": "ST-CONF", "max_power_kw": 60.0, "base_load_kw": []},
            "tariff": tariff[:1],
            "options": opts,
        }
    )

    return {"standard": standard, "tight_capacity": tight_capacity}


def assert_optimizer_conformance(
    optimizer_cls: type[ChargingOptimizer],
    config: Mapping[str, Any] | None = None,
) -> dict[str, ChargingPlan]:
    """Run all plugin conformance checks on ``optimizer_cls`` and return solved plans."""
    opt = optimizer_cls(dict(config or {}))
    assert isinstance(opt, ChargingOptimizer)
    assert opt.name
    assert opt.version
    assert isinstance(opt.capabilities, frozenset)
    assert isinstance(opt.options_schema, dict)

    scenarios = conformance_scenarios()
    results: dict[str, ChargingPlan] = {}

    for key, problem in scenarios.items():
        budget_s = problem.options.time_limit_ms / 1000.0
        plan_a = opt.solve(problem, problem.options, deadline_ts=time.perf_counter() + budget_s)
        plan_b = opt.solve(problem, problem.options, deadline_ts=time.perf_counter() + budget_s)

        # Contract round-trip & identical canonical metrics schema.
        validated = ChargingPlan.model_validate(plan_a.model_dump())
        check = validate_plan(problem, validated)
        assert check.valid, f"{opt.name}[{key}] hard constraint violation: {check.violations}"
        assert validated.metrics.reserve_violations == 0

        expected_metrics = compute_plan_metrics(
            problem, validated.sessions, station_load=validated.station_load
        )
        assert validated.metrics == expected_metrics

        # Quality faults must never be scheduled.
        assert all(s.vehicle_id != "V-BAD-QUALITY" for s in validated.sessions)

        # Determinism under the same seed (exclude variable solver wall_time_ms).
        assert plan_a.status == plan_b.status
        assert plan_a.sessions == plan_b.sessions
        assert plan_a.rejected == plan_b.rejected
        assert plan_a.metrics == plan_b.metrics

        results[key] = validated

    # Respect expired deadline immediately without hanging and report status='timeout'.
    std_prob = scenarios["standard"]
    t0 = time.perf_counter()
    timed_out = opt.solve(std_prob, std_prob.options, deadline_ts=t0 - 0.01)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 250.0, f"{opt.name} ignored expired deadline ({elapsed_ms:.1f} ms)"
    assert timed_out.status == "timeout"

    # End-to-end ProblemSource -> ChargingOptimizer -> PlanSink contract pipeline.
    source = StaticProblemSource({"RUN-CONF": std_prob})
    sink = RecordingPlanSink()
    built = source.build("RUN-CONF", at_min=0.0)
    plan = opt.solve(built, built.options, deadline_ts=time.perf_counter() + 2.0)
    res_ids = sink.submit(plan, "RUN-CONF")
    assert len(res_ids) == len(plan.sessions)

    return results
