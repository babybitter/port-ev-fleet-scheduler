# Provenance: Inspired by OR-Tools CP-SAT interval + Cumulative station modeling in
#   `优秀开源项目/bus_scheduler/core/cpsat_scheduler.py`, adapted for continuous port charging
#   horizons with TOU tariffs, outages/bookings, base load, and reserve safety invariants.
"""OR-Tools CP-SAT charging optimizer plugin (`cpsat`)."""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from ortools.sat.python import cp_model

from portev.charging.metrics import (
    EPS,
    base_load_at,
    booked_load_at,
    build_slots,
    build_station_load,
    compute_plan_metrics,
    effective_charge_rate_kw,
    usable_windows,
    vehicle_energy_bounds,
)
from portev.charging.protocols import SolveOptions, compute_config_hash
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Rejection, Session, Solver
from portev.contracts.generated.charging_problem_v1 import Charger, Vehicle

OBJECTIVE_SCALE = 10_000
TIME_SCALE = 10
"""Fixed-point scale converting minutes into tenths of a minute (0.1 min) for CP-SAT."""
POWER_SCALE = 10
"""Fixed-point scale converting kW into tenths of a kW for Cumulative capacity constraints."""


@dataclass(frozen=True, slots=True)
class _ModeCandidate:
    vehicle: Vehicle
    charger: Charger
    win_start_min: float
    win_end_min: float
    dur_min: float
    dur_scaled: int
    energy_kwh: float
    rate_kw: float
    sel: cp_model.IntVar
    start_var: cp_model.IntVar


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


def _normalized_tariff_periods(
    problem: ChargingProblem,
) -> list[tuple[int, int, float]]:
    h_s = round(float(problem.horizon.start_min) * TIME_SCALE)
    h_e = round(float(problem.horizon.end_min) * TIME_SCALE)
    points = {h_s, h_e}
    for p in problem.tariff:
        ps = max(h_s, min(h_e, round(float(p.start_min) * TIME_SCALE)))
        pe = max(h_s, min(h_e, round(float(p.end_min) * TIME_SCALE)))
        if pe > ps:
            points.add(ps)
            points.add(pe)
    ordered = sorted(points)
    segments: list[tuple[int, int, float]] = []
    for i in range(len(ordered) - 1):
        a, b = ordered[i], ordered[i + 1]
        if b <= a:
            continue
        mid_min = 0.5 * (a + b) / TIME_SCALE
        price = 0.0
        for p in problem.tariff:
            if float(p.start_min) - EPS <= mid_min < float(p.end_min) - EPS:
                price = float(p.price_per_kwh)
                break
        if segments and abs(segments[-1][2] - price) <= 1e-9 and segments[-1][1] == a:
            segments[-1] = (segments[-1][0], b, price)
        else:
            segments.append((a, b, price))
    return segments


class CpsatChargingOptimizer:
    """CP-SAT charging scheduler using OptionalIntervalVar + NoOverlap + Cumulative."""

    name = "cpsat"
    version = "1.0.1"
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
            "num_workers": {"type": "integer", "minimum": 1, "maximum": 16, "default": 1},
            "relative_gap_limit": {
                "type": "number",
                "minimum": 0.0,
                "maximum": 1.0,
                "default": 0.0,
            },
        },
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config: dict[str, Any] = dict(config or {})

    def _effective_config(self, options: SolveOptions) -> dict[str, Any]:
        merged = dict(self.config)
        if options.plugin_options:
            for key in ("num_workers", "relative_gap_limit"):
                if key in options.plugin_options:
                    merged[key] = options.plugin_options[key]
        return merged

    def _timeout_plan(
        self,
        problem: ChargingProblem,
        cfg_hash: str,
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
                engine="cp_sat",
                status="UNKNOWN",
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
            warnings=["time budget exhausted before CP-SAT found a feasible plan"],
        )

    def _candidate_rates(
        self,
        problem: ChargingProblem,
        vehicle: Vehicle,
        charger: Charger,
        w_s: float,
        w_e: float,
        slots: Sequence[tuple[float, float]],
    ) -> list[float]:
        rated_kw = effective_charge_rate_kw(vehicle, charger)
        limit = float(problem.station.max_power_kw)
        hrs: list[float] = []
        for sk, ek in slots:
            if min(w_e, ek) - max(w_s, sk) > EPS:
                mid = 0.5 * (max(w_s, sk) + min(w_e, ek))
                hrs.append(
                    max(0.0, limit - base_load_at(problem, mid) - booked_load_at(problem, mid))
                )
        if not hrs:
            return [rated_kw]
        min_hr = min(hrs)
        if min_hr >= rated_kw - 1e-3:
            return [rated_kw]
        if min_hr > 1e-3:
            return [round(min_hr, 4)]
        return []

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
        num_workers = int(cfg.get("num_workers", 1))
        rel_gap = float(cfg.get("relative_gap_limit", 0.0))

        if time.perf_counter() >= deadline_ts:
            return self._timeout_plan(problem, cfg_hash, 0.0)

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
                    engine="cp_sat",
                    status="OPTIMAL" if status == "optimal" else "INFEASIBLE",
                    objective=0.0,
                    best_bound=0.0,
                    gap=0.0,
                    wall_time_ms=round(wall_ms, 3),
                ),
                sessions=[],
                rejected=rejected,
                station_load=[],
                metrics=compute_plan_metrics(problem, []),
                warnings=[],
            )

        model: Any = cp_model.CpModel()
        h_s = round(float(problem.horizon.start_min) * TIME_SCALE)
        h_e = round(float(problem.horizon.end_min) * TIME_SCALE)
        slots = build_slots(problem.horizon)
        chargers = sorted(problem.chargers, key=lambda c: c.charger_id)
        tariff_segs = _normalized_tariff_periods(problem)

        charger_intervals: dict[str, list[cp_model.IntervalVar]] = {
            c.charger_id: [] for c in chargers
        }
        cum_intervals: list[cp_model.IntervalVar] = []
        cum_demands: list[int] = []

        for charger in chargers:
            for idx, out in enumerate(charger.outages or ()):
                os_i = max(h_s, math.floor(float(out.start_min) * TIME_SCALE))
                oe_i = min(h_e, math.ceil(float(out.end_min) * TIME_SCALE))
                if oe_i > os_i:
                    charger_intervals[charger.charger_id].append(
                        model.NewFixedSizeIntervalVar(
                            os_i, oe_i - os_i, f"out_{charger.charger_id}_{idx}"
                        )
                    )
            for idx, book in enumerate(charger.bookings or ()):
                bs_i = max(h_s, math.floor(float(book.start_min) * TIME_SCALE))
                be_i = min(h_e, math.ceil(float(book.end_min) * TIME_SCALE))
                if be_i > bs_i:
                    b_iv = model.NewFixedSizeIntervalVar(
                        bs_i, be_i - bs_i, f"book_{charger.charger_id}_{idx}"
                    )
                    charger_intervals[charger.charger_id].append(b_iv)
                    if charger.status == "available":
                        cum_intervals.append(b_iv)
                        cum_demands.append(math.ceil(float(charger.power_kw) * POWER_SCALE))

        for idx, (sk, ek) in enumerate(slots):
            mid = 0.5 * (sk + ek)
            b_kw = base_load_at(problem, mid)
            if b_kw > 1e-6:
                s_i = round(sk * TIME_SCALE)
                e_i = round(ek * TIME_SCALE)
                if e_i > s_i:
                    cum_intervals.append(
                        model.NewFixedSizeIntervalVar(s_i, e_i - s_i, f"base_{idx}")
                    )
                    cum_demands.append(math.ceil(b_kw * POWER_SCALE))

        w_tardy, w_wait, w_cost, _w_peak = _weights_of(options)
        w_tardy_i = max(0, round(w_tardy * OBJECTIVE_SCALE / TIME_SCALE))
        w_wait_i = max(0, round(w_wait * OBJECTIVE_SCALE / TIME_SCALE))
        unserved_pen = 5_000 * OBJECTIVE_SCALE

        candidates: list[_ModeCandidate] = []
        by_vehicle: dict[str, list[_ModeCandidate]] = {}
        obj_terms: list[cp_model.LinearExpr] = []
        unserved_penalties: list[int] = []

        for v_idx, (vehicle, min_kwh) in enumerate(schedulable):
            if time.perf_counter() >= deadline_ts:
                return self._timeout_plan(
                    problem, cfg_hash, (time.perf_counter() - started) * 1000.0
                )

            # Group candidate (charger, window) placements by identical duration so start/end/
            # tardiness/wait/tariff vars are created once per (vehicle, rate) instead of C times.
            raw_options: list[tuple[Charger, float, float, float, int, int, int]] = []
            has_window_capacity = False
            for charger in chargers:
                if charger.status != "available":
                    continue
                rated_kw = effective_charge_rate_kw(vehicle, charger)
                for w_s, w_e in usable_windows(vehicle, charger, problem.horizon):
                    if rated_kw * ((w_e - w_s) / 60.0) >= min_kwh - 1e-4:
                        has_window_capacity = True
                    for rate_kw in self._candidate_rates(
                        problem, vehicle, charger, w_s, w_e, slots
                    ):
                        dur_min = min_kwh / rate_kw * 60.0
                        dur_scaled = max(1, math.ceil(dur_min * TIME_SCALE - 1e-9))
                        min_st = math.ceil(w_s * TIME_SCALE - 1e-9)
                        max_en = math.floor(w_e * TIME_SCALE + 1e-9)
                        if max_en - dur_scaled < min_st:
                            continue
                        raw_options.append((charger, w_s, w_e, rate_kw, dur_scaled, min_st, max_en))

            if not raw_options:
                reason = "no_capacity" if has_window_capacity else "energy_infeasible"
                rejected.append(Rejection(vehicle_id=vehicle.vehicle_id, reason=reason))
                continue

            by_tier: dict[tuple[float, int], list[tuple[Charger, float, float, int, int]]] = (
                defaultdict(list)
            )
            for charger, w_s, w_e, rate_kw, dur_scaled, min_st, max_en in raw_options:
                by_tier[(rate_kw, dur_scaled)].append((charger, w_s, w_e, min_st, max_en))

            v_modes: list[_ModeCandidate] = []
            due_scaled = (
                round(float(vehicle.need_by_min) * TIME_SCALE)
                if vehicle.need_by_min is not None
                else h_e
            )
            ff_scaled = math.ceil(float(vehicle.free_from_min) * TIME_SCALE)

            for t_idx, ((rate_kw, dur_scaled), group) in enumerate(sorted(by_tier.items())):
                dur_min = min_kwh / rate_kw * 60.0
                g_min_st = min(item[3] for item in group)
                g_max_en = max(item[4] for item in group)
                g_max_st = g_max_en - dur_scaled

                st = model.NewIntVar(g_min_st, g_max_st, f"vst_{v_idx}_{t_idx}")
                en = model.NewIntVar(g_min_st + dur_scaled, g_max_en, f"ven_{v_idx}_{t_idx}")
                model.Add(en == st + dur_scaled)

                tier_sels: list[cp_model.IntVar] = []
                for g_idx, (charger, w_s, w_e, min_st, max_en) in enumerate(group):
                    sel = model.NewBoolVar(f"sel_{v_idx}_{t_idx}_{g_idx}")
                    if min_st > g_min_st:
                        model.Add(st >= min_st).OnlyEnforceIf(sel)
                    if max_en < g_max_en:
                        model.Add(en <= max_en).OnlyEnforceIf(sel)
                    iv = model.NewOptionalIntervalVar(
                        st, dur_scaled, en, sel, f"iv_{v_idx}_{t_idx}_{g_idx}"
                    )
                    charger_intervals[charger.charger_id].append(iv)
                    cum_intervals.append(iv)
                    cum_demands.append(math.ceil(rate_kw * POWER_SCALE))
                    tier_sels.append(sel)
                    v_modes.append(
                        _ModeCandidate(
                            vehicle=vehicle,
                            charger=charger,
                            win_start_min=w_s,
                            win_end_min=w_e,
                            dur_min=dur_min,
                            dur_scaled=dur_scaled,
                            energy_kwh=round(min_kwh, 4),
                            rate_kw=rate_kw,
                            sel=sel,
                            start_var=st,
                        )
                    )

                tier_active = model.NewBoolVar(f"tact_{v_idx}_{t_idx}")
                model.Add(sum(tier_sels) == tier_active)
                obj_terms.append(-unserved_pen * tier_active)

                tardy = model.NewIntVar(0, max(0, g_max_en - due_scaled), f"td_{v_idx}_{t_idx}")
                model.Add(tardy >= en - due_scaled).OnlyEnforceIf(tier_active)
                model.Add(tardy == 0).OnlyEnforceIf(tier_active.Not())
                if w_tardy_i > 0:
                    obj_terms.append(w_tardy_i * tardy)

                wait_var = model.NewIntVar(0, max(0, g_max_st - ff_scaled), f"wt_{v_idx}_{t_idx}")
                model.Add(wait_var >= st - ff_scaled).OnlyEnforceIf(tier_active)
                model.Add(wait_var == 0).OnlyEnforceIf(tier_active.Not())
                if w_wait_i > 0:
                    obj_terms.append(w_wait_i * wait_var)

                if len(tariff_segs) == 1:
                    fixed_cost = round(w_cost * min_kwh * tariff_segs[0][2] * OBJECTIVE_SCALE)
                    if fixed_cost > 0:
                        obj_terms.append(fixed_cost * tier_active)
                else:
                    ov_lens: list[cp_model.IntVar] = []
                    for p_idx, (pa, pb, price) in enumerate(tariff_segs):
                        if pb <= g_min_st or pa >= g_max_en:
                            continue
                        max_ov = min(dur_scaled, pb - pa)
                        ov_len = model.NewIntVar(0, max_ov, f"ol_{v_idx}_{t_idx}_{p_idx}")
                        model.Add(ov_len == 0).OnlyEnforceIf(tier_active.Not())
                        # Exact intersection of [st, en) and [pa, pb), including a
                        # session missing the period or covering both boundaries.
                        # Use linear cases to avoid the lin_max presolve issue.
                        regimes = []
                        for label, lo, hi, length in (
                            ("before", g_min_st, pa - dur_scaled, 0),
                            ("enter", pa - dur_scaled, min(pa, pb - dur_scaled), en - pa),
                            ("inside", pa, pb - dur_scaled, dur_scaled),
                            ("cover", pb - dur_scaled, pa, pb - pa),
                            ("leave", max(pa, pb - dur_scaled), pb, pb - st),
                            ("after", pb, g_max_st, 0),
                        ):
                            if max(lo, g_min_st) > min(hi, g_max_st):
                                continue
                            flag = model.NewBoolVar(f"{label}_{v_idx}_{t_idx}_{p_idx}")
                            model.Add(st >= lo).OnlyEnforceIf(flag)
                            model.Add(st <= hi).OnlyEnforceIf(flag)
                            model.Add(ov_len == length).OnlyEnforceIf(flag)
                            regimes.append(flag)
                        model.Add(sum(regimes) == tier_active)
                        ov_lens.append(ov_len)
                        coeff_price = round(
                            w_cost * rate_kw * price / (60.0 * TIME_SCALE) * OBJECTIVE_SCALE
                        )
                        if coeff_price > 0:
                            obj_terms.append(coeff_price * ov_len)
                    if ov_lens:
                        model.Add(sum(ov_lens) == dur_scaled * tier_active)

            model.Add(sum(m.sel for m in v_modes) <= 1)
            unserved_penalties.append(unserved_pen)
            by_vehicle[vehicle.vehicle_id] = v_modes
            candidates.extend(v_modes)

        if not candidates:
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
                    engine="cp_sat",
                    status="INFEASIBLE",
                    objective=None,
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

        for ivs in charger_intervals.values():
            if len(ivs) > 1:
                model.AddNoOverlap(ivs)
        if cum_intervals:
            cap_scaled = max(0, math.floor(float(problem.station.max_power_kw) * POWER_SCALE))
            model.AddCumulative(cum_intervals, cum_demands, cap_scaled)

        # Do not mistake the optional all-unserved solution for proof of
        # infeasibility when a schedule exists but carries a high objective.
        model.Add(sum(candidate.sel for candidate in candidates) >= 1)
        model.Minimize(sum(obj_terms) + sum(unserved_penalties))

        remaining_s = deadline_ts - time.perf_counter()
        if remaining_s <= 0.0:
            return self._timeout_plan(problem, cfg_hash, (time.perf_counter() - started) * 1000.0)

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max(0.001, remaining_s)
        solver.parameters.num_search_workers = 1 if options.seed is not None else num_workers
        if options.seed is not None:
            solver.parameters.random_seed = int(options.seed)
        if rel_gap > 0.0:
            solver.parameters.relative_gap_limit = rel_gap

        res_code = solver.Solve(model)
        if res_code == cp_model.MODEL_INVALID:
            raise ValueError("Invalid CP-SAT charging model")
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)

        if res_code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            if res_code == cp_model.INFEASIBLE:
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
                        engine="cp_sat",
                        status="INFEASIBLE",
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
            return self._timeout_plan(problem, cfg_hash, wall_ms)

        chosen_vehicles: set[str] = set()
        sessions: list[Session] = []
        for cand in candidates:
            if solver.Value(cand.sel) == 1:
                chosen_vehicles.add(cand.vehicle.vehicle_id)
                st_min = round(solver.Value(cand.start_var) / TIME_SCALE, 4)
                st_min = max(cand.win_start_min, min(cand.win_end_min - cand.dur_min, st_min))
                en_min = round(st_min + cand.dur_min, 4)
                soc_before = round(float(cand.vehicle.soc_pct), 4)
                soc_after = round(
                    soc_before
                    + (cand.energy_kwh / float(cand.vehicle.battery_capacity_kwh) * 100.0),
                    4,
                )
                wait_min = round(max(0.0, st_min - float(cand.vehicle.free_from_min)), 4)
                sessions.append(
                    Session(
                        vehicle_id=cand.vehicle.vehicle_id,
                        charger_id=cand.charger.charger_id,
                        start_min=round(st_min, 4),
                        end_min=en_min,
                        energy_kwh=cand.energy_kwh,
                        soc_before_pct=soc_before,
                        soc_after_pct=soc_after,
                        wait_min=wait_min,
                    )
                )

        sessions.sort(key=lambda s: (s.start_min, s.charger_id, s.vehicle_id))
        for v_id in by_vehicle:
            if v_id not in chosen_vehicles:
                rejected.append(Rejection(vehicle_id=v_id, reason="no_capacity"))

        station_load = build_station_load(sessions)
        metrics = compute_plan_metrics(problem, sessions, station_load=station_load)
        is_opt = res_code == cp_model.OPTIMAL
        obj_val = float(solver.ObjectiveValue()) / OBJECTIVE_SCALE
        bound_val = float(solver.BestObjectiveBound()) / OBJECTIVE_SCALE
        gap = abs(obj_val - bound_val) / max(1.0, abs(obj_val))

        if not sessions and rejected:
            status = "infeasible" if is_opt else "timeout"
        elif any(r.reason in {"no_capacity", "energy_infeasible"} for r in rejected):
            status = "feasible"
        else:
            status = "optimal" if is_opt and abs(obj_val - bound_val) < 1e-8 else "feasible"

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
                engine="cp_sat",
                status=status.upper(),
                objective=round(obj_val, 4),
                best_bound=round(bound_val, 4),
                gap=gap,
                wall_time_ms=wall_ms,
            ),
            sessions=sessions,
            rejected=rejected,
            station_load=station_load,
            metrics=metrics,
            warnings=[],
        )
