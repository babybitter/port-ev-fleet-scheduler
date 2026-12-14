"""Unit tests for charging protocols, registry/factory, validator, and sample conformance."""

from __future__ import annotations

import time
from importlib.metadata import EntryPoint
from typing import Any, ClassVar

import pytest

from portev.charging import (
    ChargingRegistry,
    DuplicateAlgorithmError,
    InvalidPluginOptionsError,
    PlanValidationError,
    RecordingPlanSink,
    StaticProblemSource,
    UnknownAlgorithmError,
    assert_optimizer_conformance,
    build_station_load,
    compute_plan_metrics,
    conformance_scenarios,
    create,
    list_algorithms,
    solve_with_fallback,
    validate_plan,
)
from portev.charging.heuristic import HeuristicChargingOptimizer
from portev.charging.metrics import base_load_at, session_power_kw, tariff_price_at
from portev.charging.registry import resolve_options
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Metrics, Rejection, Session


class _SampleExamplePlugin(HeuristicChargingOptimizer):
    """Minimal example plugin reusing HeuristicChargingOptimizer for conformance validation."""

    name = "sample_example"
    version = "0.1.0"
    options_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"tag": {"type": "string", "default": "demo"}},
    }


class _BrokenPlanPlugin:
    name = "broken_validator_test"
    version = "0.1.0"
    capabilities = frozenset({"earliest_available"})
    options_schema: ClassVar[dict[str, Any]] = {"type": "object", "additionalProperties": False}

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})

    def solve(self, problem: ChargingProblem, options: Any, *, deadline_ts: float) -> ChargingPlan:
        v = problem.vehicles[0]
        c = problem.chargers[0]
        # Deliberately violates charger booking/outage & reserve limits to trigger fallback.
        return ChargingPlan(
            request_id=problem.request_id,
            status="optimal",
            algorithm=Algorithm(name=self.name, version=self.version, config_hash="0000"),
            solver=None,
            sessions=[
                Session(
                    vehicle_id=v.vehicle_id,
                    charger_id=c.charger_id,
                    start_min=0.0,
                    end_min=10.0,
                    energy_kwh=10.0,
                    soc_before_pct=v.soc_pct,
                    soc_after_pct=min(100.0, v.soc_pct + 5.0),
                    wait_min=0.0,
                )
            ],
            rejected=[],
            station_load=[],
            metrics=Metrics(
                total_energy_kwh=10.0,
                energy_cost=0.0,
                peak_power_kw=60.0,
                total_wait_min=0.0,
                reserve_violations=0,
            ),
        )


def test_registry_lifecycle_options_validation_and_entry_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reg = ChargingRegistry(discover_entry_points=False)
    with pytest.raises(ValueError, match="non-empty"):

        class _Blank:
            name = ""

        reg.register(_Blank)  # type: ignore[arg-type]

    reg.register(_SampleExamplePlugin)
    assert reg.names() == ("sample_example",)

    with pytest.raises(DuplicateAlgorithmError):
        reg.register(_SampleExamplePlugin)

    with pytest.raises(ValueError, match="does not match"):

        @reg.register_as("other")
        class _Mismatch(_SampleExamplePlugin):
            pass

    @reg.register_as("decorated_sample")
    class _Decorated(_SampleExamplePlugin):
        name = "decorated_sample"

    assert "decorated_sample" in reg.names()

    with pytest.raises(InvalidPluginOptionsError):
        reg.create("sample_example", {"unknown_key": 1})

    opt = reg.create("sample_example", {"tag": "ci"})
    assert isinstance(opt, _SampleExamplePlugin)

    with pytest.raises(UnknownAlgorithmError, match="missing_algo"):
        reg.create("missing_algo")
    with pytest.raises(UnknownAlgorithmError, match="auto"):
        reg.create("auto")

    # Entry-point discovery path.
    ep_reg = ChargingRegistry(discover_entry_points=True)

    class _ExternalPlugin(_SampleExamplePlugin):
        name = "third_party_ep"

    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group="": (
            [EntryPoint(name="third_party_ep", value="fake:mod", group=group)]
            if group == "portev.charging_optimizers"
            else []
        ),
    )
    monkeypatch.setattr(EntryPoint, "load", lambda self: _ExternalPlugin)
    loaded = ep_reg.create("third_party_ep")
    assert loaded.name == "third_party_ep"

    # Global built-in algorithms list & factory.
    names = {desc.name for desc in list_algorithms()}
    assert {"heuristic", "milp_pulp"} <= names
    assert create("auto").name in {"milp_pulp", "cpsat", "heuristic"}


def test_sample_plugin_passes_conformance_and_problem_source_plan_sink() -> None:
    results = assert_optimizer_conformance(_SampleExamplePlugin, {"tag": "conformance"})
    assert len(results["standard"].sessions) == 2

    std = conformance_scenarios()["standard"]
    src = StaticProblemSource({"R1": std})
    with pytest.raises(KeyError):
        src.build("MISSING", 0.0)
    shifted = src.build("R1", at_min=30.0)
    assert shifted.horizon.start_min == 30.0
    sink = RecordingPlanSink()
    res_ids = sink.submit(results["standard"], "R1")
    assert res_ids[0].startswith("RES-R1-001-")


def test_validator_catches_all_hard_constraint_violations() -> None:
    prob = conformance_scenarios()["standard"]
    # Clean heuristic plan passes.
    opt = HeuristicChargingOptimizer()
    clean = opt.solve(prob, prob.options, deadline_ts=time.perf_counter() + 2.0)
    assert validate_plan(prob, clean).valid is True

    # 1. request_id mismatch + unknown IDs + duplicate vehicle
    bad = clean.model_copy(
        update={
            "request_id": "WRONG",
            "sessions": [
                clean.sessions[0],
                clean.sessions[0].model_copy(update={"start_min": 200.0, "end_min": 230.0}),
                clean.sessions[0].model_copy(update={"vehicle_id": "NOPE", "charger_id": "NOPE_C"}),
            ],
        }
    )
    res = validate_plan(prob, bad)
    assert not res.valid
    joined = "\n".join(res.violations)
    assert "request_id mismatch" in joined
    assert "assigned multiple sessions" in joined
    assert "unknown vehicle_id" in joined

    # 2. Quality faults, window, outage/booking overlap, reserve violation, station overload
    v_bad = prob.vehicles[2]  # quality_status="soc_outlier"
    s_bad = Session(
        vehicle_id=v_bad.vehicle_id,
        charger_id="C01",
        start_min=0.0,
        end_min=15.0,
        energy_kwh=120.0,
        soc_before_pct=50.0,
        soc_after_pct=5.0,
        wait_min=0.0,
    )
    bad2 = clean.model_copy(
        update={
            "sessions": [
                s_bad,
                Session(
                    vehicle_id="V01",
                    charger_id="C03",  # out_of_service
                    start_min=0.0,
                    end_min=60.0,
                    energy_kwh=10.0,
                    soc_before_pct=10.0,
                    soc_after_pct=18.33,
                    wait_min=0.0,
                ),
            ],
            "rejected": [Rejection(vehicle_id="V01", reason="no_capacity")],
        }
    )
    res2 = validate_plan(prob, bad2)
    assert not res2.valid
    assert res2.reserve_violations >= 1
    text2 = "\n".join(res2.violations)
    assert "quality_status=" in text2
    assert "out_of_service" in text2
    assert "overlaps booking" in text2
    assert "below reserve_soc_pct" in text2
    assert "appears in both sessions and rejected" in text2


def test_fallback_chain_recovers_from_invalid_primary_and_handles_timeout() -> None:
    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(_BrokenPlanPlugin)
    reg.register(HeuristicChargingOptimizer)

    prob = conformance_scenarios()["standard"]
    plan = solve_with_fallback(
        prob,
        algorithm="broken_validator_test",
        registry=reg,
        fallback_chain=("broken_validator_test", "heuristic"),
    )
    assert plan.status == "fallback"
    assert plan.algorithm.name == "heuristic"
    assert plan.algorithm.fallback_from == "broken_validator_test"
    assert validate_plan(prob, plan).valid is True

    expired = solve_with_fallback(
        prob,
        algorithm="heuristic",
        deadline_ts=time.perf_counter() - 0.5,
        registry=reg,
        fallback_chain=("heuristic",),
    )
    assert expired.status == "timeout"
    assert len(expired.rejected) == len(prob.vehicles)


def test_station_load_and_metrics_helper_merge_contiguous_intervals() -> None:
    s1 = Session(
        vehicle_id="A",
        charger_id="C1",
        start_min=0.0,
        end_min=30.0,
        energy_kwh=30.0,
        soc_before_pct=20.0,
        soc_after_pct=50.0,
        wait_min=0.0,
    )
    s2 = Session(
        vehicle_id="B",
        charger_id="C2",
        start_min=30.0,
        end_min=60.0,
        energy_kwh=30.0,
        soc_before_pct=20.0,
        soc_after_pct=50.0,
        wait_min=5.0,
    )
    loads = build_station_load([s1, s2])
    assert len(loads) == 1
    assert loads[0].start_min == 0.0 and loads[0].end_min == 60.0 and loads[0].power_kw == 60.0
    m = compute_plan_metrics(conformance_scenarios()["standard"], [s1, s2], station_load=loads)
    assert m.total_energy_kwh == 60.0
    assert m.total_wait_min == 5.0

    err = PlanValidationError(("bad reserve", "overload"))
    assert "bad reserve" in str(err)

    std = conformance_scenarios()["standard"]
    assert resolve_options(std.options) == {}
    assert base_load_at(std, -5.0) == 0.0
    assert base_load_at(std, 999.0) == 0.0
    assert tariff_price_at(std.tariff, 240.0) == 0.5
    assert tariff_price_at(std.tariff, 500.0) == 0.0
    assert (
        session_power_kw(
            Session(
                vehicle_id="Z",
                charger_id="C",
                start_min=5.0,
                end_min=5.0,
                energy_kwh=0.0,
                soc_before_pct=50.0,
                soc_after_pct=50.0,
                wait_min=0.0,
            )
        )
        == 0.0
    )


def test_validator_extra_boundaries_and_non_class_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    std = conformance_scenarios()["standard"]
    # Negative base_load + overlapping sessions on C02 + window/outage/energy/station violations
    bad_prob = std.model_copy(
        update={
            "station": std.station.model_copy(update={"max_power_kw": 50.0, "base_load_kw": [-1.0]})
        }
    )
    opt = HeuristicChargingOptimizer()
    clean = opt.solve(std, std.options, deadline_ts=time.perf_counter() + 2.0)

    s_a = Session(
        vehicle_id="V01",
        charger_id="C02",
        start_min=45.0,
        end_min=55.0,
        energy_kwh=1.0,
        soc_before_pct=20.0,
        soc_after_pct=95.0,
        wait_min=0.0,
    )
    s_b = Session(
        vehicle_id="V02",
        charger_id="C02",
        start_min=50.0,
        end_min=250.0,
        energy_kwh=220.0,
        soc_before_pct=30.0,
        soc_after_pct=80.0,
        wait_min=0.0,
    )
    bad_plan = clean.model_copy(
        update={
            "sessions": [s_a, s_b],
            "metrics": clean.metrics.model_copy(update={"reserve_violations": 2}),
        }
    )
    res = validate_plan(bad_prob, bad_plan)
    assert not res.valid
    joined = "\n".join(res.violations)
    assert "negative values" in joined
    assert "overlapping sessions" in joined
    assert "overlaps outage" in joined
    assert "exceeds target_soc_pct" in joined
    assert "outside horizon" in joined
    assert "power " in joined
    assert "metrics.reserve_violations" in joined

    ep_reg = ChargingRegistry(discover_entry_points=True)
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group="": (
            [EntryPoint(name="bad_ep", value="fake:fn", group=group)]
            if group == "portev.charging_optimizers"
            else []
        ),
    )
    monkeypatch.setattr(EntryPoint, "load", lambda self: lambda: None)
    with pytest.raises(TypeError, match="did not resolve to a class"):
        ep_reg.create("bad_ep")

    # Also validate auto entry-point lookup and infeasible fallback return path
    monkeypatch.setattr(
        EntryPoint,
        "load",
        lambda self: type("_AutoEP", (HeuristicChargingOptimizer,), {"name": "heuristic"}),
    )
    auto_reg = ChargingRegistry(discover_entry_points=True)
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group="": (
            [EntryPoint(name="heuristic", value="fake:cls", group=group)]
            if group == "portev.charging_optimizers"
            else []
        ),
    )
    assert auto_reg.create("auto", fallback_chain=("heuristic",)).name == "heuristic"

    # Also validate fallback returns last valid infeasible plan when secondary cannot improve.
    class _InfeasPlugin(_BrokenPlanPlugin):
        name = "infeas_p"

        def solve(
            self, problem: ChargingProblem, options: Any, *, deadline_ts: float
        ) -> ChargingPlan:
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
                metrics=compute_plan_metrics(problem, []),
            )

    infeas_reg = ChargingRegistry(discover_entry_points=False)
    infeas_reg.register(_InfeasPlugin)
    res_infeas = solve_with_fallback(
        std,
        algorithm="infeas_p",
        registry=infeas_reg,
        fallback_chain=("infeas_p",),
    )
    assert res_infeas.status == "infeasible"
