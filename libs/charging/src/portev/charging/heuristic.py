"""Earliest-available charger heuristic plugin (`heuristic`)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from itertools import pairwise
from typing import Any, ClassVar

from portev.charging.metrics import (
    EPS,
    base_load_at,
    booked_load_at,
    build_station_load,
    charger_blocked_intervals,
    compute_plan_metrics,
    effective_charge_rate_kw,
    session_power_kw,
    subtract_blocked_windows,
    usable_windows,
    vehicle_energy_bounds,
)
from portev.charging.protocols import SolveOptions, compute_config_hash
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Rejection, Session, Solver
from portev.contracts.generated.charging_problem_v1 import Charger, Vehicle


class HeuristicChargingOptimizer:
    """Greedy earliest-completion charging optimizer respecting hard constraints."""

    name = "heuristic"
    version = "1.0.0"
    capabilities = frozenset(
        {
            "earliest_available",
            "site_power_limit",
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
            "respect_need_by": {"type": "boolean", "default": True},
            "allow_throttled_rate": {"type": "boolean", "default": True},
        },
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config: dict[str, Any] = dict(config or {})

    def _effective_config(self, options: SolveOptions) -> dict[str, Any]:
        merged = dict(self.config)
        if options.plugin_options:
            for key in ("respect_need_by", "allow_throttled_rate"):
                if key in options.plugin_options:
                    merged[key] = options.plugin_options[key]
        return merged

    def _station_breakpoints(
        self,
        problem: ChargingProblem,
        planned: Sequence[Session],
        lo: float,
        hi: float,
    ) -> list[float]:
        pts: set[float] = {lo, hi}
        t = float(problem.horizon.start_min)
        step = float(problem.horizon.slot_min)
        h_end = float(problem.horizon.end_min)
        while t < h_end - EPS:
            if lo + EPS < t < hi - EPS:
                pts.add(t)
            t += step
        for ch in problem.chargers:
            for booking in ch.bookings or ():
                for edge in (float(booking.start_min), float(booking.end_min)):
                    if lo + EPS < edge < hi - EPS:
                        pts.add(edge)
        for sess in planned:
            for edge in (float(sess.start_min), float(sess.end_min)):
                if lo + EPS < edge < hi - EPS:
                    pts.add(edge)
        return sorted(pts)

    def _headroom_on(
        self,
        problem: ChargingProblem,
        planned: Sequence[Session],
        start_min: float,
        end_min: float,
        rate_kw: float,
    ) -> bool:
        limit = float(problem.station.max_power_kw)
        pts = self._station_breakpoints(problem, planned, start_min, end_min)
        for a, b in pairwise(pts):
            if b - a <= EPS:
                continue
            mid = 0.5 * (a + b)
            existing = sum(
                session_power_kw(s) for s in planned if float(s.start_min) <= mid < float(s.end_min)
            )
            used = existing + rate_kw + base_load_at(problem, mid) + booked_load_at(problem, mid)
            if used > limit + 1e-4:
                return False
        return True

    def _min_headroom_in(
        self,
        problem: ChargingProblem,
        planned: Sequence[Session],
        lo: float,
        hi: float,
    ) -> float:
        limit = float(problem.station.max_power_kw)
        pts = self._station_breakpoints(problem, planned, lo, hi)
        min_hr = limit
        for a, b in pairwise(pts):
            if b - a <= EPS:
                continue
            mid = 0.5 * (a + b)
            existing = sum(
                session_power_kw(s) for s in planned if float(s.start_min) <= mid < float(s.end_min)
            )
            hr = limit - existing - base_load_at(problem, mid) - booked_load_at(problem, mid)
            min_hr = min(min_hr, max(0.0, hr))
        return min_hr

    def _find_earliest_slot(
        self,
        problem: ChargingProblem,
        vehicle: Vehicle,
        charger: Charger,
        min_kwh: float,
        occupied: Sequence[tuple[float, float]],
        planned: Sequence[Session],
        *,
        allow_throttled_rate: bool,
    ) -> tuple[float, float, float, float] | None:
        base_windows = usable_windows(vehicle, charger, problem.horizon)
        if not base_windows:
            return None
        windows: list[tuple[float, float]] = []
        for w_s, w_e in base_windows:
            windows.extend(subtract_blocked_windows(w_s, w_e, occupied))
        rated_kw = effective_charge_rate_kw(vehicle, charger)

        best: tuple[float, float, float, float] | None = None
        for w_s, w_e in windows:
            rates = [rated_kw]
            if allow_throttled_rate:
                hr = self._min_headroom_in(problem, planned, w_s, w_e)
                if 1e-3 < hr < rated_kw - 1e-3:
                    rates.append(round(hr, 4))

            starts = self._station_breakpoints(problem, planned, w_s, w_e)[:-1]
            for rate_kw in rates:
                dur_min = min_kwh / rate_kw * 60.0
                if dur_min > (w_e - w_s) + EPS:
                    continue
                for s_cand in starts:
                    e_cand = s_cand + dur_min
                    if e_cand > w_e + EPS:
                        break
                    if self._headroom_on(problem, planned, s_cand, e_cand, rate_kw):
                        cand = (round(e_cand, 4), round(s_cand, 4), min_kwh, rate_kw)
                        if best is None or (cand[0], cand[1]) < (best[0], best[1]):
                            best = cand
                        break
        return best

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
        respect_need_by = bool(cfg.get("respect_need_by", True))
        allow_throttled = bool(cfg.get("allow_throttled_rate", True))

        rejected: list[Rejection] = []
        candidates: list[tuple[Vehicle, float]] = []

        for vehicle in problem.vehicles:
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
            candidates.append((vehicle, bounds.min_kwh))

        def _order_key(item: tuple[Vehicle, float]) -> tuple[float, float, str]:
            veh = item[0]
            due = (
                float(veh.need_by_min)
                if respect_need_by and veh.need_by_min is not None
                else float(veh.free_to_min or problem.horizon.end_min)
            )
            return (due, float(veh.free_from_min), veh.vehicle_id)

        candidates.sort(key=_order_key)
        chargers = sorted(problem.chargers, key=lambda c: c.charger_id)
        occupied: dict[str, list[tuple[float, float]]] = {
            c.charger_id: charger_blocked_intervals(c) for c in chargers
        }

        sessions: list[Session] = []
        timed_out = False

        for idx, (vehicle, min_kwh) in enumerate(candidates):
            if time.perf_counter() >= deadline_ts:
                timed_out = True
                for rem_v, _ in candidates[idx:]:
                    rejected.append(Rejection(vehicle_id=rem_v.vehicle_id, reason="timeout"))
                break

            best_choice: tuple[float, float, str, float, float] | None = None
            has_window_capacity = False
            for charger in chargers:
                if charger.status != "available":
                    continue
                rate_kw = effective_charge_rate_kw(vehicle, charger)
                raw_windows = usable_windows(vehicle, charger, problem.horizon)
                for w_s, w_e in raw_windows:
                    if rate_kw * ((w_e - w_s) / 60.0) >= min_kwh - 1e-4:
                        has_window_capacity = True
                slot = self._find_earliest_slot(
                    problem,
                    vehicle,
                    charger,
                    min_kwh,
                    occupied[charger.charger_id],
                    sessions,
                    allow_throttled_rate=allow_throttled,
                )
                if slot is not None:
                    e_min, s_min, energy_kwh, _used_rate = slot
                    candidate = (e_min, s_min, charger.charger_id, energy_kwh)
                    if best_choice is None or (candidate[0], candidate[1], candidate[2]) < (
                        best_choice[0],
                        best_choice[1],
                        best_choice[2],
                    ):
                        best_choice = (*candidate, 0.0)

            if best_choice is None:
                reason = "no_capacity" if has_window_capacity else "energy_infeasible"
                rejected.append(Rejection(vehicle_id=vehicle.vehicle_id, reason=reason))
                continue

            e_min, s_min, ch_id, energy_kwh, _ = best_choice
            soc_before = round(float(vehicle.soc_pct), 4)
            soc_after = round(
                soc_before + (energy_kwh / float(vehicle.battery_capacity_kwh) * 100.0), 4
            )
            wait_min = round(max(0.0, s_min - float(vehicle.free_from_min)), 4)
            sessions.append(
                Session(
                    vehicle_id=vehicle.vehicle_id,
                    charger_id=ch_id,
                    start_min=round(s_min, 4),
                    end_min=round(e_min, 4),
                    energy_kwh=round(energy_kwh, 4),
                    soc_before_pct=soc_before,
                    soc_after_pct=soc_after,
                    wait_min=wait_min,
                )
            )
            occupied[ch_id].append((s_min, e_min))

        station_load = build_station_load(sessions)
        metrics = compute_plan_metrics(problem, sessions, station_load=station_load)
        wall_ms = round((time.perf_counter() - started) * 1000.0, 3)

        if timed_out:
            status = "timeout"
        elif not sessions and any(
            r.reason in {"no_capacity", "energy_infeasible", "quality_invalid", "horizon_exceeded"}
            for r in rejected
        ):
            status = "infeasible"
        elif any(r.reason in {"no_capacity", "energy_infeasible"} for r in rejected):
            status = "feasible"
        else:
            status = "optimal"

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
                engine="greedy",
                status=status,
                objective=metrics.energy_cost + metrics.total_wait_min,
                best_bound=None,
                gap=None,
                wall_time_ms=wall_ms,
            ),
            sessions=sessions,
            rejected=rejected,
            station_load=station_load,
            metrics=metrics,
            warnings=[],
        )
