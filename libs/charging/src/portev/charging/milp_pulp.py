# Copyright 2025 UChicago Argonne, LLC All right reserved
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://github.com/argonne-vci/Opti-VGI/blob/main/LICENSE
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Provenance: Adapted and extended from Opti-VGI
#   (`优秀开源项目/opti-vgi/optivgi/scm/pulp_numerical_algorithm.py`).
# Port fixes per architecture plan: decoupled ChargingProblem/ChargingPlan DTOs, variable horizon
# grid, TOU tariff cost, station power & base-load limits, outages/bookings, target SOC upper
# bound, and strict solver status + time-limit handling via OR-Tools linear MIP backends in PuLP.
"""PuLP MILP charging optimizer plugin (`milp_pulp`)."""

from __future__ import annotations

import datetime
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, ClassVar

import pulp
from ortools.math_opt.python import mathopt
from pulp import LpSolveStats
from pulp.apis.core import LpSolver, LpSolver_API

from portev.charging.metrics import (
    EPS,
    base_load_at,
    booked_load_at,
    build_slots,
    build_station_load,
    compute_plan_metrics,
    effective_charge_rate_kw,
    interval_energy_cost,
    usable_windows,
    vehicle_energy_bounds,
)
from portev.charging.protocols import SolveOptions, compute_config_hash
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Rejection, Session, Solver
from portev.contracts.generated.charging_problem_v1 import Charger, Vehicle


@dataclass(frozen=True, slots=True)
class _CandidatePlacement:
    vehicle: Vehicle
    charger: Charger
    start_min: float
    end_min: float
    energy_kwh: float
    rate_kw: float
    cost: float
    wait_min: float
    tardiness_min: float


class OrtoolsLinearSolver(LpSolver_API):
    """In-memory PuLP 4.x ``LpSolver_API`` backed by OR-Tools MathOpt (GSCIP or HiGHS).

    Using ``ortools.math_opt`` directly avoids spawning external binaries or temporary
    files while solving full continuous+discrete ``pulp.LpProblem`` MILP formulations.
    """

    name = "ORTOOLS_MATHOPT"

    _ENGINE_MAP: ClassVar[dict[str, mathopt.SolverType]] = {
        "gscip": mathopt.SolverType.GSCIP,
        "scip": mathopt.SolverType.GSCIP,
        "highs": mathopt.SolverType.HIGHS,
    }

    def __init__(
        self,
        *,
        engine: str = "auto",
        time_limit_ms: int = 2000,
        relative_gap: float = 0.0,
        msg: bool = False,
    ) -> None:
        LpSolver.__init__(self, mip=True, msg=msg, timeLimit=time_limit_ms / 1000.0)
        self.requested_engine = engine.lower()
        self.time_limit_ms = max(1, int(time_limit_ms))
        self.relative_gap = float(relative_gap)
        self.resolved_engine = "gscip"
        self.best_bound: float | None = None
        self.objective_value: float | None = None
        self.has_incumbent: bool = False

    def _select_backend(self) -> tuple[str, mathopt.SolverType]:
        if self.requested_engine == "auto":
            return "gscip", mathopt.SolverType.GSCIP
        solver_type = self._ENGINE_MAP.get(self.requested_engine)
        if solver_type is None:
            raise pulp.PulpSolverError(
                f"requested OR-Tools MIP backend {self.requested_engine!r} unavailable"
            )
        return self.requested_engine, solver_type

    def available(self) -> bool:
        return self.requested_engine == "auto" or self.requested_engine in self._ENGINE_MAP

    def actualSolve(self, lp: pulp.LpProblem, callback: Any = None, **kwargs: Any) -> LpSolveStats:
        t0 = time.perf_counter()
        engine_name, solver_type = self._select_backend()
        self.resolved_engine = engine_name

        model = mathopt.Model(name=lp.name or "pulp_milp")
        var_map: dict[int, mathopt.Variable] = {}
        for var in lp.exported_variables():
            lb = -math.inf if var.lowBound is None else float(var.lowBound)
            ub = math.inf if var.upBound is None else float(var.upBound)
            if var.cat == pulp.LpBinary:
                var_map[var.id] = model.add_binary_variable(name=var.name)
            elif var.cat == pulp.LpInteger:
                var_map[var.id] = model.add_integer_variable(lb=lb, ub=ub, name=var.name)
            else:
                var_map[var.id] = model.add_variable(lb=lb, ub=ub, name=var.name)

        constraints = list(lp.constraints())
        for con in constraints:
            if (time.perf_counter() - t0) * 1000.0 >= self.time_limit_ms:
                return LpSolveStats(
                    solver=self.resolved_engine,
                    status=pulp.LpSolveStatus.TimeLimit,
                    has_solution=False,
                    time=time.perf_counter() - t0,
                    objective=None,
                    best_bound=None,
                    num_variables=len(var_map),
                    num_constraints=len(constraints),
                    is_mip=bool(lp.isMIP()),
                )
            lb = -math.inf
            ub = math.inf
            if con.sense == pulp.LpConstraintEQ:
                lb = ub = -float(con.constant)
            elif con.sense == pulp.LpConstraintLE:
                ub = -float(con.constant)
            elif con.sense == pulp.LpConstraintGE:
                lb = -float(con.constant)
            row = model.add_linear_constraint(lb=lb, ub=ub, name=con.name)
            for var, coeff in con.items():
                row.set_coefficient(var_map[var.id], float(coeff))

        if lp.objective is not None:
            for var, coeff in lp.objective.items():
                model.objective.set_linear_coefficient(var_map[var.id], float(coeff))
            model.objective.offset = float(lp.objective.constant)
        model.objective.is_maximize = lp.sense == pulp.LpMaximize

        rem_ms = int(self.time_limit_ms - (time.perf_counter() - t0) * 1000.0)
        if rem_ms <= 0:
            return LpSolveStats(
                solver=self.resolved_engine,
                status=pulp.LpSolveStatus.TimeLimit,
                has_solution=False,
                time=time.perf_counter() - t0,
                objective=None,
                best_bound=None,
                num_variables=len(var_map),
                num_constraints=len(constraints),
                is_mip=bool(lp.isMIP()),
            )
        params = mathopt.SolveParameters(
            time_limit=datetime.timedelta(milliseconds=rem_ms),
            relative_gap_tolerance=self.relative_gap if self.relative_gap > 0.0 else None,
        )
        res = mathopt.solve(model, solver_type, params=params)
        elapsed = time.perf_counter() - t0
        status_enum = pulp.LpSolveStatus
        reason = res.termination.reason
        TR = mathopt.TerminationReason

        if reason == TR.OPTIMAL:
            solve_status = status_enum.Optimal
        elif reason in (TR.INFEASIBLE, TR.INFEASIBLE_OR_UNBOUNDED):
            solve_status = status_enum.Infeasible
        elif reason == TR.UNBOUNDED:
            solve_status = status_enum.Unbounded
        else:
            solve_status = status_enum.TimeLimit

        has_solution = bool(res.has_primal_feasible_solution())
        self.has_incumbent = has_solution
        if has_solution:
            var_vals = res.variable_values()
            values = [(var.id, float(var_vals[var_map[var.id]])) for var in lp.exported_variables()]
            lp._model.set_variable_values(values)
            self.objective_value = float(res.objective_value())
            bound = float(res.best_objective_bound())
            self.best_bound = bound if math.isfinite(bound) and abs(bound) < 1e18 else None

        return LpSolveStats(
            solver=self.resolved_engine,
            status=solve_status,
            has_solution=has_solution,
            time=elapsed,
            objective=self.objective_value,
            best_bound=self.best_bound,
            num_variables=len(var_map),
            num_constraints=len(constraints),
            is_mip=bool(lp.isMIP()),
        )


def _weights_of(options: SolveOptions) -> tuple[float, float, float, float]:
    w = options.weights
    if w is None:
        return (1.0, 0.3, 0.2, 0.05)
    return (
        float(w.tardiness if w.tardiness is not None else 1.0),
        float(w.queue_wait if w.queue_wait is not None else 0.3),
        float(w.energy_cost if w.energy_cost is not None else 0.2),
        float(w.peak_power if w.peak_power is not None else 0.05),
    )


def _slot_headroom(problem: ChargingProblem, slots: Sequence[tuple[float, float]]) -> list[float]:
    limit = float(problem.station.max_power_kw)
    headrooms: list[float] = []
    for a, b in slots:
        mid = 0.5 * (a + b)
        hr = limit - base_load_at(problem, mid) - booked_load_at(problem, mid)
        headrooms.append(max(0.0, hr))
    return headrooms


class MilpPulpChargingOptimizer:
    """Time-indexed MILP charging scheduler formulated in PuLP with TOU tariffs & site limits."""

    name = "milp_pulp"
    version = "1.0.0"
    capabilities = frozenset(
        {
            "tariff",
            "site_power_limit",
            "peak_power",
            "tardiness",
            "queue_wait",
            "outages",
            "bookings",
            "base_load",
            "reserve_safety",
        }
    )
    options_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "solver_engine": {
                "type": "string",
                "enum": ["auto", "gscip", "scip", "highs"],
                "default": "auto",
            },
            "relative_gap": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.0},
        },
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config: dict[str, Any] = dict(config or {})

    def _effective_config(self, options: SolveOptions) -> dict[str, Any]:
        merged = dict(self.config)
        if options.plugin_options:
            for key in ("solver_engine", "relative_gap"):
                if key in options.plugin_options:
                    merged[key] = options.plugin_options[key]
        return merged

    def _timeout_plan(
        self,
        problem: ChargingProblem,
        cfg_hash: str,
        engine: str,
        wall_ms: float,
    ) -> ChargingPlan:
        return ChargingPlan(
            request_id=problem.request_id,
            status="timeout",
            algorithm=Algorithm(
                name=self.name,
                version=self.version,
                config_hash=cfg_hash,
                fallback_from=None,
            ),
            solver=Solver(
                engine=engine,
                status="TimeLimit",
                objective=None,
                best_bound=None,
                gap=None,
                wall_time_ms=round(wall_ms, 3),
            ),
            sessions=[],
            rejected=[
                Rejection(vehicle_id=v.vehicle_id, reason="timeout") for v in problem.vehicles
            ],
            station_load=[],
            metrics=compute_plan_metrics(problem, []),
            warnings=["time budget exhausted before MILP solve completed"],
        )

    def _enumerate_candidates(
        self,
        problem: ChargingProblem,
        vehicle: Vehicle,
        min_kwh: float,
        chargers: Sequence[Charger],
        slots: Sequence[tuple[float, float]],
        slot_hr: Sequence[float],
    ) -> tuple[list[_CandidatePlacement], bool]:
        candidates: list[_CandidatePlacement] = []
        has_window_capacity = False
        step = float(problem.horizon.slot_min)

        for charger in chargers:
            if charger.status != "available":
                continue
            rated_kw = effective_charge_rate_kw(vehicle, charger)
            windows = usable_windows(vehicle, charger, problem.horizon)
            for w_s, w_e in windows:
                if rated_kw * ((w_e - w_s) / 60.0) >= min_kwh - 1e-4:
                    has_window_capacity = True

                # Include rated power and throttled headroom when station limit < rated_kw.
                rates = [rated_kw]
                overlapping_hr = [
                    slot_hr[idx]
                    for idx, (sk, ek) in enumerate(slots)
                    if min(w_e, ek) - max(w_s, sk) > EPS
                ]
                if overlapping_hr:
                    min_hr = min(overlapping_hr)
                    if 1e-3 < min_hr < rated_kw - 1e-3:
                        rates.append(round(min_hr, 4))

                for rate_kw in rates:
                    dur_min = min_kwh / rate_kw * 60.0
                    if dur_min > (w_e - w_s) + EPS:
                        continue

                    starts: list[float] = [w_s]
                    start_step = min(step, max(5.0, dur_min)) if step > 15.0 else step
                    tick = w_s + start_step
                    # Align also to problem horizon slot ticks inside (w_s, w_e).
                    for sk, _ek in slots:
                        if w_s + EPS < sk <= w_e - dur_min + EPS:
                            starts.append(sk)
                    while tick <= w_e - dur_min + EPS:
                        starts.append(tick)
                        tick += start_step

                    seen_starts: list[float] = []
                    for s_cand in sorted(starts):
                        if seen_starts and abs(s_cand - seen_starts[-1]) <= 1e-4:
                            continue
                        seen_starts.append(s_cand)
                        e_cand = s_cand + dur_min
                        if e_cand > w_e + EPS:
                            continue
                        feasible_hr = True
                        for sk, ek in slots:
                            if min(e_cand, ek) - max(s_cand, sk) > EPS:
                                mid = 0.5 * (max(s_cand, sk) + min(e_cand, ek))
                                avail = (
                                    float(problem.station.max_power_kw)
                                    - base_load_at(problem, mid)
                                    - booked_load_at(problem, mid)
                                )
                                if rate_kw > avail + 1e-4:
                                    feasible_hr = False
                                    break
                        if not feasible_hr:
                            continue
                        cost = interval_energy_cost(problem.tariff, s_cand, e_cand, rate_kw)
                        wait_min = max(0.0, s_cand - float(vehicle.free_from_min))
                        tardy = (
                            max(0.0, e_cand - float(vehicle.need_by_min))
                            if vehicle.need_by_min is not None
                            else 0.0
                        )
                        candidates.append(
                            _CandidatePlacement(
                                vehicle=vehicle,
                                charger=charger,
                                start_min=round(s_cand, 4),
                                end_min=round(e_cand, 4),
                                energy_kwh=round(min_kwh, 4),
                                rate_kw=rate_kw,
                                cost=cost,
                                wait_min=wait_min,
                                tardiness_min=tardy,
                            )
                        )
        return candidates, has_window_capacity

    def solve(
        self,
        problem: ChargingProblem,
        options: SolveOptions,
        *,
        deadline_ts: float,
    ) -> ChargingPlan:
        started = time.perf_counter()
        cfg = self._effective_config(options)
        cfg_hash = compute_config_hash(cfg)
        req_engine = str(cfg.get("solver_engine", "auto"))
        rel_gap = float(cfg.get("relative_gap", 0.0))

        if time.perf_counter() >= deadline_ts:
            return self._timeout_plan(problem, cfg_hash, req_engine, 0.0)

        rejected: list[Rejection] = []
        schedulable: list[tuple[Vehicle, float]] = []
        for vehicle in sorted(problem.vehicles, key=lambda v: v.vehicle_id):
            if vehicle.quality_status != "valid":
                rejected.append(Rejection(vehicle_id=vehicle.vehicle_id, reason="quality_invalid"))
                continue
            v_start = max(float(problem.horizon.start_min), float(vehicle.free_from_min))
            v_end = (
                float(problem.horizon.end_min)
                if vehicle.free_to_min is None
                else min(float(problem.horizon.end_min), float(vehicle.free_to_min))
            )
            if v_end <= v_start + EPS:
                rejected.append(Rejection(vehicle_id=vehicle.vehicle_id, reason="horizon_exceeded"))
                continue
            bounds = vehicle_energy_bounds(vehicle)
            if bounds.infeasible_reason == "energy_infeasible":
                rejected.append(
                    Rejection(vehicle_id=vehicle.vehicle_id, reason="energy_infeasible")
                )
                continue
            if bounds.min_kwh <= 1e-6:
                continue
            schedulable.append((vehicle, bounds.min_kwh))

        if not schedulable:
            wall_ms = (time.perf_counter() - started) * 1000.0
            metrics = compute_plan_metrics(problem, [])
            status = "infeasible" if rejected else "optimal"
            return ChargingPlan(
                request_id=problem.request_id,
                status=status,
                algorithm=Algorithm(
                    name=self.name,
                    version=self.version,
                    config_hash=cfg_hash,
                    fallback_from=None,
                ),
                solver=Solver(
                    engine=req_engine,
                    status="Optimal" if status == "optimal" else "Infeasible",
                    objective=0.0,
                    best_bound=0.0,
                    gap=0.0,
                    wall_time_ms=round(wall_ms, 3),
                ),
                sessions=[],
                rejected=rejected,
                station_load=[],
                metrics=metrics,
                warnings=[],
            )

        slots = build_slots(problem.horizon)
        slot_hr = _slot_headroom(problem, slots)
        chargers = sorted(problem.chargers, key=lambda c: c.charger_id)

        all_cands: list[_CandidatePlacement] = []
        by_vehicle: dict[str, list[int]] = {}
        for vehicle, min_kwh in schedulable:
            if time.perf_counter() >= deadline_ts:
                return self._timeout_plan(
                    problem, cfg_hash, req_engine, (time.perf_counter() - started) * 1000.0
                )
            v_cands, has_win = self._enumerate_candidates(
                problem, vehicle, min_kwh, chargers, slots, slot_hr
            )
            if not v_cands:
                reason = "no_capacity" if has_win else "energy_infeasible"
                rejected.append(Rejection(vehicle_id=vehicle.vehicle_id, reason=reason))
                continue
            start_idx = len(all_cands)
            all_cands.extend(v_cands)
            by_vehicle[vehicle.vehicle_id] = list(range(start_idx, len(all_cands)))

        if not all_cands:
            wall_ms = (time.perf_counter() - started) * 1000.0
            return ChargingPlan(
                request_id=problem.request_id,
                status="infeasible",
                algorithm=Algorithm(
                    name=self.name,
                    version=self.version,
                    config_hash=cfg_hash,
                    fallback_from=None,
                ),
                solver=Solver(
                    engine=req_engine,
                    status="Infeasible",
                    objective=0.0,
                    best_bound=None,
                    gap=None,
                    wall_time_ms=round(wall_ms, 3),
                ),
                sessions=[],
                rejected=rejected,
                station_load=[],
                metrics=compute_plan_metrics(problem, []),
                warnings=[],
            )

        w_tardy, w_wait, w_cost, w_peak = _weights_of(options)
        prob = pulp.LpProblem("portev_charging_milp", pulp.LpMinimize)
        z = {idx: prob.add_variable(f"z_{idx}", 0, 1, "Binary") for idx in range(len(all_cands))}
        max_cap = float(problem.station.max_power_kw)
        peak_var = prob.add_variable("station_peak_kw", 0.0, max_cap, "Continuous")

        unserved_penalty = 5000.0
        obj_terms = [w_peak * peak_var]
        for idx, cand in enumerate(all_cands):
            if idx % 200 == 0 and time.perf_counter() >= deadline_ts:
                return self._timeout_plan(
                    problem, cfg_hash, req_engine, (time.perf_counter() - started) * 1000.0
                )
            coeff = (
                -unserved_penalty
                + w_tardy * cand.tardiness_min
                + w_wait * cand.wait_min
                + w_cost * cand.cost
                + 1e-4 * cand.start_min
            )
            obj_terms.append(coeff * z[idx])
        prob.setObjective(pulp.lpSum(obj_terms) + unserved_penalty * len(by_vehicle))

        for v_id, indices in by_vehicle.items():
            prob.addConstraint(pulp.lpSum(z[i] for i in indices) <= 1, name=f"one_{v_id}")

        # Group constraints on horizon slot segments (plus sub-slot splits only when slot_min > 15)
        # so build + solve stays fast and strictly within deadline_ts.
        if float(problem.horizon.slot_min) > 15.0:
            pts: set[float] = {float(a) for a, _ in slots} | {float(problem.horizon.end_min)}
            for cand in all_cands:
                pts.add(cand.start_min)
                pts.add(cand.end_min)
            intervals = sorted(pts)
        else:
            intervals = [float(a) for a, _ in slots] + [float(problem.horizon.end_min)]

        for seg_idx, (a, b) in enumerate(pairwise(intervals)):
            if seg_idx % 20 == 0 and time.perf_counter() >= deadline_ts:
                return self._timeout_plan(
                    problem, cfg_hash, req_engine, (time.perf_counter() - started) * 1000.0
                )
            if b - a <= EPS:
                continue
            active_on_charger: dict[str, list[int]] = {}
            active_all: list[int] = []
            for idx, cand in enumerate(all_cands):
                if min(cand.end_min, b) - max(cand.start_min, a) > EPS:
                    active_on_charger.setdefault(cand.charger.charger_id, []).append(idx)
                    active_all.append(idx)
            for ch_id, idxs in active_on_charger.items():
                if len(idxs) > 1:
                    prob.addConstraint(
                        pulp.lpSum(z[i] for i in idxs) <= 1,
                        name=f"ch_{ch_id}_{seg_idx}",
                    )
            if active_all:
                mid = 0.5 * (a + b)
                headroom = max(
                    0.0,
                    max_cap - base_load_at(problem, mid) - booked_load_at(problem, mid),
                )
                power_expr = pulp.lpSum(all_cands[i].rate_kw * z[i] for i in active_all)
                prob.addConstraint(power_expr <= headroom, name=f"cap_{seg_idx}")
                prob.addConstraint(power_expr <= peak_var, name=f"pk_{seg_idx}")

        remaining_ms = int((deadline_ts - time.perf_counter()) * 1000.0)
        if remaining_ms <= 0:
            return self._timeout_plan(
                problem, cfg_hash, req_engine, (time.perf_counter() - started) * 1000.0
            )

        solver = OrtoolsLinearSolver(
            engine=req_engine,
            time_limit_ms=remaining_ms,
            relative_gap=rel_gap,
            msg=False,
        )
        stats = prob.solve(solver)
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)

        if not solver.has_incumbent:
            if stats.status == pulp.LpSolveStatus.Infeasible:
                for v_id in by_vehicle:
                    rejected.append(Rejection(vehicle_id=v_id, reason="no_capacity"))
                return ChargingPlan(
                    request_id=problem.request_id,
                    status="infeasible",
                    algorithm=Algorithm(
                        name=self.name,
                        version=self.version,
                        config_hash=cfg_hash,
                        fallback_from=None,
                    ),
                    solver=Solver(
                        engine=solver.resolved_engine,
                        status="Infeasible",
                        objective=None,
                        best_bound=None,
                        gap=None,
                        wall_time_ms=wall_ms,
                    ),
                    sessions=[],
                    rejected=rejected,
                    station_load=[],
                    metrics=compute_plan_metrics(problem, []),
                    warnings=[],
                )
            return self._timeout_plan(problem, cfg_hash, solver.resolved_engine, wall_ms)

        chosen_vehicles: set[str] = set()
        sessions: list[Session] = []
        for idx, cand in enumerate(all_cands):
            val = z[idx].varValue
            if val is not None and val > 0.5:
                chosen_vehicles.add(cand.vehicle.vehicle_id)
                soc_before = round(float(cand.vehicle.soc_pct), 4)
                soc_after = round(
                    soc_before
                    + (cand.energy_kwh / float(cand.vehicle.battery_capacity_kwh) * 100.0),
                    4,
                )
                sessions.append(
                    Session(
                        vehicle_id=cand.vehicle.vehicle_id,
                        charger_id=cand.charger.charger_id,
                        start_min=cand.start_min,
                        end_min=cand.end_min,
                        energy_kwh=cand.energy_kwh,
                        soc_before_pct=soc_before,
                        soc_after_pct=soc_after,
                        wait_min=round(cand.wait_min, 4),
                    )
                )

        sessions.sort(key=lambda s: (s.start_min, s.charger_id, s.vehicle_id))
        for v_id in by_vehicle:
            if v_id not in chosen_vehicles:
                rejected.append(Rejection(vehicle_id=v_id, reason="no_capacity"))

        station_load = build_station_load(sessions)
        metrics = compute_plan_metrics(problem, sessions, station_load=station_load)

        is_optimal = stats.status == pulp.LpSolveStatus.Optimal
        gap: float | None = None
        if solver.objective_value is not None and solver.best_bound is not None:
            denom = max(1.0, abs(solver.objective_value))
            gap = round(abs(solver.objective_value - solver.best_bound) / denom, 6)

        if not sessions and rejected:
            status = "infeasible" if is_optimal else "timeout"
        elif any(r.reason in {"no_capacity", "energy_infeasible"} for r in rejected):
            status = "feasible"
        else:
            status = "optimal" if is_optimal else "feasible"

        return ChargingPlan(
            request_id=problem.request_id,
            status=status,
            algorithm=Algorithm(
                name=self.name,
                version=self.version,
                config_hash=cfg_hash,
                fallback_from=None,
            ),
            solver=Solver(
                engine=solver.resolved_engine,
                status="Optimal" if is_optimal else "TimeLimit",
                objective=round(float(solver.objective_value), 4)
                if solver.objective_value is not None
                else None,
                best_bound=round(float(solver.best_bound), 4)
                if solver.best_bound is not None
                else None,
                gap=gap,
                wall_time_ms=wall_ms,
            ),
            sessions=sessions,
            rejected=rejected,
            station_load=station_load,
            metrics=metrics,
            warnings=[],
        )
