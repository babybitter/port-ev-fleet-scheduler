"""Tests for ``joint_rolling`` and ``cpsat_rolling`` dispatch policies and guardrails."""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import replace as dc_replace
from pathlib import Path
from typing import Any

import pytest

import portev.charging.registry as charging_registry
from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.charging import (
    ChargingRegistry,
    HeuristicChargingOptimizer,
)
from portev.charging import policies as charging_policies
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Metrics, Rejection
from portev.dispatch import make, names
from portev.eval.summary import evaluate
from portev.persistence.pack import read_pack
from portev.sim import (
    Assign,
    Assignment,
    DecisionContext,
    FleetWorld,
    Observation,
    QualityStatus,
    SimEngine,
    TaskStatus,
    load_scenario,
)

PACK_DIR = Path(__file__).resolve().parents[3] / "docs" / "数据集"


@pytest.fixture(scope="module")
def raw_scenarios() -> dict[str, dict[str, Any]]:
    return contracts_from_pack(read_pack(PACK_DIR))


def _run_policy(
    raw_scenarios: dict[str, dict[str, Any]],
    scenario_id: str,
    policy_name: str,
    *,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[float]]:
    sc = load_scenario(raw_scenarios[scenario_id])
    dispatcher = make(policy_name)
    latencies: list[float] = []
    inner_decide = dispatcher.decide

    def _timed(obs: Observation, ctx: DecisionContext):
        t0 = time.perf_counter()
        out = inner_decide(obs, ctx)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        return out

    dispatcher.decide = _timed  # type: ignore[method-assign]
    run_id = f"test-{scenario_id}-{policy_name}"
    engine = SimEngine.load(
        sc,
        FleetWorld(sc),
        dispatcher,
        run_id=run_id,
        seed=int(raw_scenarios[scenario_id]["seed"]),
        config=config,
    )
    events = []
    while not engine.outcome:
        events.extend(engine.step_to().events)
    evaluation = evaluate(
        sc,
        events,
        run_id=run_id,
        policy=policy_name,
        seed=int(raw_scenarios[scenario_id]["seed"]),
        replan_latency_ms=latencies,
    )
    return evaluation.summary.to_json(), latencies


def test_importing_portev_charging_does_not_import_sim_or_dispatch() -> None:
    code = (
        "import sys, portev.charging; "
        "bad = [m for m in sys.modules if m.startswith(('portev.sim', 'portev.dispatch'))]; "
        "assert not bad, f'unexpected imports: {bad}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_policies_are_registered_idempotently() -> None:
    registered = set(names())
    assert {"fcfs_baseline", "rolling_heuristic", "joint_rolling", "cpsat_rolling"} <= registered
    assert charging_policies.register_charging_policies() == ()


def test_joint_rolling_and_cpsat_rolling_deterministic_and_within_latency_budget(
    raw_scenarios: dict[str, dict[str, Any]],
) -> None:
    for policy_name in ("joint_rolling", "cpsat_rolling"):
        s1, lat1 = _run_policy(raw_scenarios, "S006", policy_name)
        s2, _lat2 = _run_policy(raw_scenarios, "S006", policy_name)
        assert s1["reserve_violations"] == 0
        assert s1["on_time_completion_rate_pct"] == s2["on_time_completion_rate_pct"]
        assert s1["mean_tardiness_min"] == s2["mean_tardiness_min"]
        assert s1["energy_per_completed_task_kwh"] == s2["energy_per_completed_task_kwh"]
        p95 = sorted(lat1)[int(0.95 * (len(lat1) - 1))]
        assert p95 <= 2000.0


def test_cpsat_rolling_outperforms_rolling_heuristic_on_stress_s006(
    raw_scenarios: dict[str, dict[str, Any]],
) -> None:
    rh, _ = _run_policy(raw_scenarios, "S006", "rolling_heuristic")
    cp, cp_lat = _run_policy(raw_scenarios, "S006", "cpsat_rolling")
    assert cp["reserve_violations"] == 0
    assert cp["on_time_completion_rate_pct"] >= rh["on_time_completion_rate_pct"]
    assert max(cp_lat) <= 2000.0


def test_guardrails_fallback_on_invalid_plan_and_preview_rejection(
    raw_scenarios: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BadOptimizer(HeuristicChargingOptimizer):
        name = "bad_opt"

        def solve(
            self, problem: ChargingProblem, options: Any, *, deadline_ts: float
        ) -> ChargingPlan:
            return ChargingPlan(
                request_id=problem.request_id,
                status="optimal",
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
                    reserve_violations=99,
                ),
            )

    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(_BadOptimizer)
    reg.register(HeuristicChargingOptimizer)
    monkeypatch.setattr(charging_policies, "DEFAULT_FALLBACK_CHAIN", ("bad_opt", "heuristic"))
    monkeypatch.setattr(
        charging_policies,
        "solve_with_fallback",
        lambda prob, **kw: charging_registry.solve_with_fallback(
            prob,
            algorithm=kw["algorithm"],
            deadline_ts=kw["deadline_ts"],
            registry=reg,
            fallback_chain=("bad_opt", "heuristic"),
        ),
    )

    summary, _ = _run_policy(
        raw_scenarios, "S001", "joint_rolling", config={"charging_budget_ms": 200}
    )
    assert summary["reserve_violations"] == 0
    assert summary["on_time_completion_rate_pct"] >= 90.0

    # Simulate ctx.preview rejecting the CP-SAT selected action -> must fall back cleanly.
    sc = load_scenario(raw_scenarios["S001"])
    eng = SimEngine.load(
        sc,
        FleetWorld(sc),
        make("cpsat_rolling"),
        run_id="preview-guard",
        seed=int(raw_scenarios["S001"]["seed"]),
    )
    orig_preview: Any = DecisionContext.preview
    calls = {"n": 0}

    def _flaky_preview(self: Any, action: Any):
        calls["n"] += 1
        out = orig_preview(self, action)
        if calls["n"] > 20 and isinstance(action, Assign) and isinstance(out, Assignment):
            return None
        return out

    monkeypatch.setattr(DecisionContext, "preview", _flaky_preview)
    step = eng.step_to(stop_at_decision_point=True)
    assert step.events


def test_empty_and_quarantined_edge_cases(
    raw_scenarios: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sc = load_scenario(raw_scenarios["S001"])
    eng = SimEngine.load(
        sc,
        FleetWorld(sc),
        make("cpsat_rolling"),
        run_id="edge-check",
        seed=int(raw_scenarios["S001"]["seed"]),
    )
    captured: dict[str, Any] = {}
    orig = eng._dispatcher.decide

    def _capture(obs: Observation, ctx: DecisionContext):
        captured["obs"] = obs
        captured["ctx"] = ctx
        return orig(obs, ctx)

    eng._dispatcher.decide = _capture  # type: ignore[method-assign]
    eng.step_to(stop_at_decision_point=True)
    obs, ctx = captured["obs"], captured["ctx"]

    done_obs = dc_replace(
        obs,
        tasks={k: dc_replace(v, status=TaskStatus.COMPLETED) for k, v in obs.tasks.items()},
    )
    assert charging_policies.JointRollingDispatcher().decide(done_obs, ctx) == ()
    assert charging_policies.CpsatRollingDispatcher().decide(done_obs, ctx) == ()

    quar_obs = dc_replace(
        obs,
        vehicles={
            k: dc_replace(v, quality=QualityStatus.SOC_OUTLIER) for k, v in obs.vehicles.items()
        },
    )
    jr_out = charging_policies.JointRollingDispatcher().decide(quar_obs, ctx)
    cp_out = charging_policies.CpsatRollingDispatcher().decide(quar_obs, ctx)
    assert jr_out == ()
    assert cp_out == ()

    # Capture an observation BEFORE step 1 assigns tasks (using a fresh engine).
    eng2 = SimEngine.load(
        sc,
        FleetWorld(sc),
        make("cpsat_rolling"),
        run_id="rich-check",
        seed=int(raw_scenarios["S001"]["seed"]),
    )
    cap2: dict[str, Any] = {}

    def _cap_before(obs: Observation, ctx: DecisionContext):
        cap2["obs"] = obs
        cap2["ctx"] = ctx
        return ()

    eng2._dispatcher.decide = _cap_before  # type: ignore[method-assign]
    eng2.step_to(stop_at_decision_point=True)
    base_obs, base_ctx = cap2["obs"], cap2["ctx"]

    # Exercise outages, non-empty TOU tariff, expired bookings, and station cap fallback.
    from portev.domain import KilowattHours, Minutes, Window
    from portev.sim import ChargerStatus, Reservation, TariffPeriod, TariffType

    first_cid = next(iter(base_obs.chargers))
    rich_chargers = dict(base_obs.chargers)
    cview = rich_chargers[first_cid]
    rich_chargers[first_cid] = dc_replace(
        cview,
        status=ChargerStatus.OCCUPIED,
        busy_until_min=15.0,
        outages=(Window(Minutes(20.0), Minutes(35.0)), Window(Minutes(0.0), Minutes(1.0))),
        reservations=(
            Reservation("V99", Window(Minutes(40.0), Minutes(55.0)), KilowattHours(10.0)),
            Reservation("V98", Window(Minutes(0.0), Minutes(1.0)), KilowattHours(5.0)),
        ),
    )
    second_cid = sorted(base_obs.chargers)[1]
    rich_chargers[second_cid] = dc_replace(
        rich_chargers[second_cid], status=ChargerStatus.OUT_OF_SERVICE
    )
    third_cid = sorted(base_obs.chargers)[2]
    rich_chargers[third_cid] = dc_replace(rich_chargers[third_cid], status=ChargerStatus.STALE)
    low_v = next(iter(base_obs.vehicles.values()))
    low_vf = dc_replace(
        low_v.when_free,
        soc_pct=25.0,  # type: ignore[arg-type]
        available_from_min=10.0,  # type: ignore[arg-type]
    )
    rich_vehicles = dict(base_obs.vehicles)
    rich_vehicles[low_v.vehicle_id] = dc_replace(low_v, when_free=low_vf)
    rich_obs = dc_replace(
        base_obs,
        moment=dc_replace(base_obs.moment, now=5.0),  # type: ignore[arg-type]
        chargers=rich_chargers,
        vehicles=rich_vehicles,
        tariff=(
            TariffPeriod(Window(Minutes(0.0), Minutes(60.0)), 1.2, TariffType.PEAK),
            TariffPeriod(Window(Minutes(60.0), Minutes(480.0)), 0.4, TariffType.VALLEY),
        ),
    )
    prob = charging_policies._build_charging_problem(
        rich_obs,
        base_ctx,
        [rich_vehicles[low_v.vehicle_id]],
        list(rich_obs.tasks.values())[:2],
        algorithm="heuristic",
        time_limit_ms=150,
    )
    assert prob.chargers[0].status == "available"
    assert any(c.status == "out_of_service" for c in prob.chargers)
    assert any(c.status == "stale" for c in prob.chargers)
    assert charging_policies._station_capacity_kw(rich_obs, base_ctx, ["MISSING"]) == 1.0

    cp_out_rich = charging_policies.CpsatRollingDispatcher(budget_ms=200).decide(rich_obs, base_ctx)
    assert len(cp_out_rich) == 1

    # Force the low-level fallback helper directly on an observation with waiting tasks.
    fb_actions = charging_policies._fallback_decision(rich_obs, base_ctx, "forced_test")
    assert len(fb_actions) == 1 and "[forced_test]" in fb_actions[0].rationale

    # Also cover CP-SAT fallback when CpSolver returns INFEASIBLE/UNKNOWN.
    from ortools.sat.python import cp_model

    orig_solve = cp_model.CpSolver.Solve
    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, m, *a, **k: cp_model.INFEASIBLE)
    fb_inf = charging_policies.CpsatRollingDispatcher(budget_ms=200).decide(rich_obs, base_ctx)
    assert len(fb_inf) == 1 and "[cpsat_fallback]" in fb_inf[0].rationale
    monkeypatch.setattr(cp_model.CpSolver, "Solve", orig_solve)

    # Zero-station fallback in _station_capacity_kw and empty-vehicle choices.
    from types import SimpleNamespace

    no_st_ctx: Any = SimpleNamespace(scenario=SimpleNamespace(domain=SimpleNamespace(stations={})))
    assert charging_policies._station_capacity_kw(rich_obs, no_st_ctx, []) == 1.0
    empty_chg_obs = dc_replace(rich_obs, chargers={})
    assert charging_policies._station_capacity_kw(empty_chg_obs, base_ctx, []) == 1.0
    no_choices, _ = charging_policies._enumerate_choices(
        rich_obs, base_ctx, list(rich_obs.tasks.values())[:1], []
    )
    assert no_choices == []

    # Cover GiveUp when no vehicle can take any task, plus rich TOU tariff on joint_rolling.
    empty_v_obs = dc_replace(rich_obs, vehicles={})
    cp_empty = charging_policies.CpsatRollingDispatcher(budget_ms=100).decide(empty_v_obs, base_ctx)
    assert len(cp_empty) == 1 and cp_empty[0].kind == "give_up"

    jr_rich = charging_policies.JointRollingDispatcher(budget_ms=150).decide(rich_obs, base_ctx)
    assert len(jr_rich) == 1

    # Cover JointRollingDispatcher when charging plan fails validation (heuristic_fallback path).
    bad_plan = ChargingPlan(
        request_id=prob.request_id,
        status="infeasible",
        algorithm=Algorithm(name="heuristic", version="1.0", config_hash="0"),
        solver=None,
        sessions=[],
        rejected=[],
        station_load=[],
        metrics=Metrics(
            total_energy_kwh=0.0,
            energy_cost=0.0,
            peak_power_kw=0.0,
            total_wait_min=0.0,
            reserve_violations=0,
        ),
    )
    orig_swb = charging_policies.solve_with_fallback
    monkeypatch.setattr(charging_policies, "solve_with_fallback", lambda *a, **k: bad_plan)
    jr_fb = charging_policies.JointRollingDispatcher(budget_ms=150).decide(rich_obs, base_ctx)
    assert len(jr_fb) == 1 and "[heuristic_fallback]" in jr_fb[0].rationale
    monkeypatch.setattr(charging_policies, "solve_with_fallback", orig_swb)

    # Cover CpsatRollingDispatcher when solver picks zero tasks (cpsat_empty_fallback path)
    # and when ctx.preview rejects the selected action (cpsat_preview_guard path).
    from ortools.sat.python import cp_model as _cpm

    solved_flag = {"done": False}

    class _FakeSolverEmpty:
        def __init__(self, val: int) -> None:
            self._val = val

        @property
        def parameters(self) -> Any:
            return SimpleNamespace()

        def Solve(self, model: Any) -> Any:
            solved_flag["done"] = True
            return _cpm.FEASIBLE

        def Value(self, var: Any) -> int:
            return self._val

    monkeypatch.setattr(_cpm, "CpSolver", lambda: _FakeSolverEmpty(0))
    cp_empty_sel = charging_policies.CpsatRollingDispatcher(budget_ms=200).decide(
        rich_obs, base_ctx
    )
    assert len(cp_empty_sel) == 1 and "[cpsat_empty_fallback]" in cp_empty_sel[0].rationale

    solved_flag["done"] = False
    monkeypatch.setattr(_cpm, "CpSolver", lambda: _FakeSolverEmpty(1))

    rejected_once = {"done": False}

    class _RejectOnceCtx:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        @property
        def scenario(self) -> Any:
            return self._inner.scenario

        @property
        def config(self) -> Any:
            return self._inner.config

        def rng(self, name: str) -> Any:
            return self._inner.rng(name)

        def consider(self, *cands: Any) -> None:
            self._inner.consider(*cands)

        def preview(self, action: Any) -> Any:
            out = self._inner.preview(action)
            if solved_flag["done"] and not rejected_once["done"]:
                rejected_once["done"] = True
                return None
            return out

    try:
        cp_guard = charging_policies.CpsatRollingDispatcher(budget_ms=200).decide(
            rich_obs, _RejectOnceCtx(base_ctx)
        )
    finally:
        monkeypatch.undo()
    assert len(cp_guard) == 1 and "[cpsat_preview_guard]" in cp_guard[0].rationale

    # Cover throttled rate branch in CpsatChargingOptimizer._candidate_rates.
    throttled_prob = ChargingProblem.model_validate(
        {
            "request_id": "CPSAT-THR",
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
                    "empty_kwh_per_km": 2.0,
                    "energy_need_kwh": 30.0,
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
            "station": {"station_id": "ST1", "max_power_kw": 45.0, "base_load_kw": []},
            "tariff": [],
            "options": {"algorithm": "cpsat", "time_limit_ms": 1000, "seed": 1},
        }
    )
    from portev.charging import create, validate_plan

    t_plan = create("cpsat").solve(
        throttled_prob, throttled_prob.options, deadline_ts=time.perf_counter() + 2.0
    )
    assert t_plan.status == "optimal"
    assert validate_plan(throttled_prob, t_plan).valid is True
    # Zero-headroom slot returns empty rates cleanly (infeasible).
    zero_hr = throttled_prob.model_copy(
        update={"station": throttled_prob.station.model_copy(update={"max_power_kw": 5.0})}
    )
    zh_plan = create("cpsat").solve(zero_hr, zero_hr.options, deadline_ts=time.perf_counter() + 2.0)
    assert zh_plan.status == "infeasible"
    assert charging_policies._tariff_price_at(rich_obs, 999.0) == 0.4
