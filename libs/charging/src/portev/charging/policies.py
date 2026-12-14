"""Joint rolling-horizon dispatch policies backed by charging optimizers and CP-SAT.

This module is intentionally NOT imported by ``portev.charging.__init__`` so the
API process can import ``portev.charging`` without loading simulation or dispatch
kernel internals (enforced by ``test_api_imports_no_simulation_or_worker_internals``).
Worker and batch-evaluation entrypoints import this module explicitly to register
``joint_rolling`` and ``cpsat_rolling`` on ``portev.dispatch.POLICIES``.
"""

from __future__ import annotations

import itertools
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from ortools.sat.python import cp_model

from portev.charging.registry import DEFAULT_FALLBACK_CHAIN, solve_with_fallback
from portev.charging.validator import validate_plan
from portev.contracts import ChargingProblem
from portev.contracts.generated.charging_problem_v1 import (
    Booking,
    Horizon,
    Options,
    Period,
    Station,
    Weights,
)
from portev.contracts.generated.charging_problem_v1 import Charger as ProblemCharger
from portev.contracts.generated.charging_problem_v1 import Vehicle as ProblemVehicle
from portev.contracts.generated.charging_problem_v1 import Window as ProblemWindow
from portev.dispatch.registry import POLICIES
from portev.dispatch.rolling import (
    BONUS_BY_PRIORITY,
    FINISHING,
    LATE_BY_PRIORITY,
    NEAR_THE_THRESHOLD,
    USED,
    WAITED,
    RollingHeuristic,
    first_come_first_served,
)
from portev.domain import (
    ChargingStation,
    KilowattHours,
    Percent,
    soc_to_kwh,
)
from portev.sim import (
    Action,
    Assign,
    Assignment,
    Candidate,
    ChargerStatus,
    DecisionContext,
    GiveUp,
    Observation,
    QualityStatus,
    TaskView,
    VehicleView,
)

JOINT_LOOKAHEAD_MIN = 30.0
MAX_JOINT_TASKS = 12
DEFAULT_JOINT_BUDGET_MS = 400
DEFAULT_CPSAT_BUDGET_MS = 1200
FAST_CHARGE_BUFFER_PCT = 5.0
LOW_SOC_CHARGE_BONUS = 220
CP_SAT_TIME_SCALE = 10
MAX_CP_SAT_HORIZON_MIN = 240.0

_CHARGER_STATUS_MAP: dict[ChargerStatus, str] = {
    ChargerStatus.AVAILABLE: "available",
    ChargerStatus.OCCUPIED: "available",
    ChargerStatus.OUT_OF_SERVICE: "out_of_service",
    ChargerStatus.STALE: "stale",
}


@dataclass(frozen=True, slots=True)
class _TaskChoice:
    """One feasible candidate ``(task, vehicle, mode)`` verified by ``ctx.preview``."""

    task_view: TaskView
    vehicle_id: str
    action: Assign
    assignment: Assignment
    charger_id: str | None
    charge_start_min: float
    charge_end_min: float
    is_fast_charge: bool
    tou_cost: float
    base_score: float


@dataclass(frozen=True, slots=True)
class _ChargerSlot:
    """One feasible standalone charging window for a vehicle inside the CP-SAT lookahead."""

    charger_id: str
    start_min: float
    end_min: float
    energy_kwh: float
    tou_cost: float


def _cfg(ctx: DecisionContext) -> Mapping[str, Any]:
    """Return a read-only view of ``ctx.config``, handling ``None`` cleanly."""
    return ctx.config or {}


def _tariff_price_at(obs: Observation, minute: float) -> float:
    """Look up TOU price at ``minute``, defaulting to flat 0.5 when tariff is empty."""
    if not obs.tariff:
        return 0.5
    for period in obs.tariff:
        if period.window.start_min <= minute < period.window.end_min:
            return float(period.price_per_kwh)
    return float(obs.tariff[-1].price_per_kwh)


def _interval_tou_cost(
    obs: Observation, start_min: float, end_min: float, power_kw: float
) -> float:
    """Integrate TOU energy cost across ``[start_min, end_min]`` at constant ``power_kw``."""
    if end_min <= start_min + 1e-9 or power_kw <= 0.0:
        return 0.0
    if not obs.tariff:
        return (end_min - start_min) / 60.0 * power_kw * 0.5
    breakpoints = {start_min, end_min}
    for period in obs.tariff:
        if start_min < period.window.start_min < end_min:
            breakpoints.add(float(period.window.start_min))
        if start_min < period.window.end_min < end_min:
            breakpoints.add(float(period.window.end_min))
    pts = sorted(breakpoints)
    total = 0.0
    for a, b in itertools.pairwise(pts):
        if b - a <= 1e-9:
            continue
        mid = 0.5 * (a + b)
        price = _tariff_price_at(obs, mid)
        total += (b - a) / 60.0 * power_kw * price
    return total


def _joint_waiting_window(obs: Observation) -> list[TaskView]:
    """Select up to ``MAX_JOINT_TASKS`` highest-priority waiting tasks within lookahead."""
    waiting = first_come_first_served(obs.tasks.values())
    if not waiting:
        return []
    first_release = float(waiting[0].task.release_min)
    in_win = [
        tv for tv in waiting if float(tv.task.release_min) <= first_release + JOINT_LOOKAHEAD_MIN
    ]
    in_win.sort(
        key=lambda tv: (
            float(tv.task.deadline_min),
            int(tv.task.priority),
            float(tv.task.release_min),
            tv.task_id,
        )
    )
    return in_win[:MAX_JOINT_TASKS]


def _select_vehicles(obs: Observation, limit: int = 10) -> list[VehicleView]:
    """Pick the soonest-available valid vehicles for joint optimization."""
    valid = [view for view in obs.vehicles.values() if view.quality == QualityStatus.VALID]
    valid.sort(key=lambda v: (float(v.when_free.available_from_min), v.vehicle_id))
    return valid[:limit]


def _station_capacity_kw(
    obs: Observation, ctx: DecisionContext, charger_ids: Sequence[str]
) -> float:
    """Compute aggregate station power cap across stations owning ``charger_ids``."""
    by_station: dict[str, ChargingStation] = dict(ctx.scenario.domain.stations)
    station_ids = {
        obs.chargers[cid].charger.station_id for cid in charger_ids if cid in obs.chargers
    }
    caps = [float(by_station[st_id].max_power_kw) for st_id in station_ids if st_id in by_station]
    if caps:
        return max(1.0, sum(caps))
    return max(
        1.0,
        sum(
            float(obs.chargers[cid].charger.power_kw) for cid in charger_ids if cid in obs.chargers
        ),
    )


def _build_charging_problem(
    obs: Observation,
    ctx: DecisionContext,
    vehicles: Sequence[VehicleView],
    tasks: Sequence[TaskView],
    *,
    algorithm: str,
    time_limit_ms: int,
) -> ChargingProblem:
    """Translate the current rolling observation into a contract ``ChargingProblem``."""
    now = float(obs.moment.now)
    shift_end = float(obs.shift.end_min)
    horizon_end = max(now + 60.0, min(shift_end, now + MAX_CP_SAT_HORIZON_MIN))
    if horizon_end <= now + 1.0:
        horizon_end = now + 60.0

    first_task = tasks[0] if tasks else None
    prob_vehicles: list[ProblemVehicle] = []
    for vv in vehicles:
        vf = vv.when_free
        v = vf.vehicle
        cur_kwh = float(soc_to_kwh(vf.soc_pct, v.battery_capacity_kwh))
        target_kwh = float(soc_to_kwh(v.charge_target_pct, v.battery_capacity_kwh))
        energy_need = max(0.0, round(target_kwh - cur_kwh, 4))
        prob_vehicles.append(
            ProblemVehicle(
                vehicle_id=v.vehicle_id,
                node_id=vf.node_id,
                free_from_min=max(now, float(vf.available_from_min)),
                free_to_min=shift_end,
                battery_capacity_kwh=float(v.battery_capacity_kwh),
                soc_pct=float(vf.soc_pct),
                reserve_soc_pct=float(v.reserve_soc_pct),
                target_soc_pct=float(v.charge_target_pct),
                empty_kwh_per_km=float(v.empty_kwh_per_km),
                max_charge_rate_kw=120.0,
                energy_need_kwh=energy_need,
                need_by_min=float(first_task.task.deadline_min) if first_task is not None else None,
                quality_status=cast(Any, str(vv.quality.value)),
            )
        )

    prob_chargers: list[ProblemCharger] = []
    for cid in sorted(obs.chargers):
        cview = obs.chargers[cid]
        ch = cview.charger
        status_str = _CHARGER_STATUS_MAP.get(cview.status, "available")
        avail_from = max(now, float(ch.available_from_min), float(cview.busy_until_min))
        avail_to = min(shift_end, float(ch.available_to_min))
        if avail_to <= avail_from:
            avail_to = avail_from
        outages = [
            ProblemWindow(
                start_min=max(now, float(o.start_min)),
                end_min=min(shift_end, float(o.end_min)),
            )
            for o in cview.outages
            if float(o.end_min) > now + 1e-6
        ]
        bookings = [
            Booking(
                vehicle_id=r.vehicle_id,
                start_min=float(r.window.start_min),
                end_min=float(r.window.end_min),
            )
            for r in cview.reservations
            if float(r.window.end_min) > now + 1e-6
        ]
        prob_chargers.append(
            ProblemCharger(
                charger_id=ch.charger_id,
                node_id=ch.node_id,
                power_kw=float(ch.power_kw),
                status=status_str,  # type: ignore[arg-type]
                available_from_min=avail_from,
                available_to_min=avail_to,
                outages=outages,
                bookings=bookings,
            )
        )

    max_station_kw = _station_capacity_kw(obs, ctx, [c.charger_id for c in prob_chargers])
    periods = [
        Period(
            start_min=float(p.window.start_min),
            end_min=float(p.window.end_min),
            price_per_kwh=float(p.price_per_kwh),
            period_type=p.period_type.value
            if p.period_type.value in {"valley", "flat", "peak", "sharp"}
            else "flat",
        )
        for p in obs.tariff
    ]

    seed = int(_cfg(ctx).get("seed", ctx.scenario.domain.seed))
    return ChargingProblem(
        request_id=f"{obs.scenario_id}-d{obs.moment.decision}",
        scenario_id=obs.scenario_id,
        horizon=Horizon(start_min=now, end_min=horizon_end, slot_min=5.0),
        vehicles=prob_vehicles,
        chargers=prob_chargers,
        station=Station(station_id=f"{obs.scenario_id}-POOL", max_power_kw=max_station_kw),
        tariff=periods,
        options=Options(
            algorithm=algorithm,  # type: ignore[arg-type]
            time_limit_ms=max(50, min(30_000, int(time_limit_ms))),
            seed=seed,
            plugin_options={},
            weights=Weights(
                tardiness=1.0,
                queue_wait=0.3,
                energy_cost=0.25,
                peak_power=0.05,
                plan_deviation=0.0,
            ),
        ),
    )


def _fast_charge_kwh_target(
    vehicle_view: VehicleView,
    task_view: TaskView,
    ctx: DecisionContext,
) -> KilowattHours | None:
    """Compute a safe reduced ``charge_to_kwh`` above reserve + buffer for ``task_view``."""
    vf = vehicle_view.when_free
    v = vf.vehicle
    cap = v.battery_capacity_kwh
    cur_kwh = float(soc_to_kwh(vf.soc_pct, cap))
    try:
        empty_leg = ctx.scenario.domain.travel.empty(vf.node_id, task_view.task.origin_node)
        empty_kwh = float(empty_leg.distance_km) * float(v.empty_kwh_per_km)
    except Exception:
        return None
    task_kwh = float(task_view.task.loaded_distance_km) * float(
        task_view.task.loaded_kwh_per_km
    ) + float(task_view.task.handling_energy_kwh)
    safe_floor_soc = Percent(min(95.0, float(v.reserve_soc_pct) + FAST_CHARGE_BUFFER_PCT))
    safe_floor_kwh = float(soc_to_kwh(safe_floor_soc, v.battery_capacity_kwh))
    needed_total = max(safe_floor_kwh, cur_kwh) + empty_kwh + task_kwh
    target_soc_cap = float(soc_to_kwh(v.charge_target_pct, v.battery_capacity_kwh))
    if needed_total >= target_soc_cap - 1.0:
        return None
    return KilowattHours(round(min(cap, needed_total), 3))


def _enumerate_choices(
    obs: Observation,
    ctx: DecisionContext,
    tasks: Sequence[TaskView],
    vehicles: Sequence[VehicleView],
) -> tuple[list[_TaskChoice], dict[str, list[Candidate]]]:
    """Enumerate kernel-verified direct and charging choices for ``(tasks x vehicles)``."""
    choices: list[_TaskChoice] = []
    refused: dict[str, list[Candidate]] = defaultdict(list)

    for tv in tasks:
        task = tv.task
        prio = int(task.priority)
        late_w = float(LATE_BY_PRIORITY.get(prio, 1.0))
        bonus_w = float(BONUS_BY_PRIORITY.get(prio, 0.0))
        for vv in vehicles:
            vid = vv.vehicle_id
            direct = Assign(vid, tv.task_id)
            out = ctx.preview(direct)
            direct_ok = isinstance(out, Assignment)
            if direct_ok:
                score = (
                    late_w * float(out.tardiness_min)
                    + USED * float(out.energy_kwh)
                    + FINISHING * float(out.finish_min)
                    - bonus_w
                )
                choices.append(
                    _TaskChoice(
                        task_view=tv,
                        vehicle_id=vid,
                        action=direct,
                        assignment=out,
                        charger_id=None,
                        charge_start_min=float(out.depart_min),
                        charge_end_min=float(out.depart_min),
                        is_fast_charge=False,
                        tou_cost=0.0,
                        base_score=score,
                    )
                )
            else:
                refused[tv.task_id].append(Candidate(direct, out))

            near_threshold = float(vv.when_free.soc_pct) <= (
                float(vv.when_free.vehicle.charge_threshold_pct) + NEAR_THE_THRESHOLD
            )
            if direct_ok and not near_threshold:
                continue

            fast_target: KilowattHours | None = None
            if not direct_ok:
                fast_target = _fast_charge_kwh_target(vv, tv, ctx)

            for cid in sorted(obs.chargers):
                full_ask = Assign(vid, tv.task_id, cid)
                full_out = ctx.preview(full_ask)
                if isinstance(full_out, Assignment):
                    charge = full_out.charge
                    ch_power = float(obs.chargers[cid].charger.power_kw)
                    tou_cost = (
                        _interval_tou_cost(
                            obs, float(charge.start_min), float(charge.end_min), ch_power
                        )
                        if charge is not None
                        else 0.0
                    )
                    low_soc_bonus = (
                        LOW_SOC_CHARGE_BONUS
                        if float(vv.when_free.soc_pct)
                        <= float(vv.when_free.vehicle.charge_threshold_pct)
                        else 0.0
                    )
                    score = (
                        late_w * float(full_out.tardiness_min)
                        + WAITED * float(full_out.charge_wait_min)
                        + USED * float(full_out.energy_kwh)
                        + 4.0 * tou_cost
                        + FINISHING * float(full_out.finish_min)
                        - bonus_w
                        - low_soc_bonus
                    )
                    choices.append(
                        _TaskChoice(
                            task_view=tv,
                            vehicle_id=vid,
                            action=full_ask,
                            assignment=full_out,
                            charger_id=cid,
                            charge_start_min=float(charge.start_min)
                            if charge is not None
                            else float(full_out.depart_min),
                            charge_end_min=float(charge.end_min)
                            if charge is not None
                            else float(full_out.depart_min),
                            is_fast_charge=False,
                            tou_cost=tou_cost,
                            base_score=score,
                        )
                    )
                    continue

                refused[tv.task_id].append(Candidate(full_ask, full_out))

                if fast_target is not None:
                    fast_ask = Assign(vid, tv.task_id, cid, fast_target)
                    fast_out = ctx.preview(fast_ask)
                    if isinstance(fast_out, Assignment):
                        charge = fast_out.charge
                        ch_power = float(obs.chargers[cid].charger.power_kw)
                        tou_cost = (
                            _interval_tou_cost(
                                obs, float(charge.start_min), float(charge.end_min), ch_power
                            )
                            if charge is not None
                            else 0.0
                        )
                        score = (
                            late_w * float(fast_out.tardiness_min)
                            + WAITED * float(fast_out.charge_wait_min)
                            + USED * float(fast_out.energy_kwh)
                            + 4.0 * tou_cost
                            + FINISHING * float(fast_out.finish_min)
                            - bonus_w
                        )
                        choices.append(
                            _TaskChoice(
                                task_view=tv,
                                vehicle_id=vid,
                                action=fast_ask,
                                assignment=fast_out,
                                charger_id=cid,
                                charge_start_min=float(charge.start_min)
                                if charge is not None
                                else float(fast_out.depart_min),
                                charge_end_min=float(charge.end_min)
                                if charge is not None
                                else float(fast_out.depart_min),
                                is_fast_charge=True,
                                tou_cost=tou_cost,
                                base_score=score,
                            )
                        )
                    else:
                        refused[tv.task_id].append(Candidate(fast_ask, fast_out))

    return choices, refused


def _fallback_decision(
    obs: Observation,
    ctx: DecisionContext,
    reason: str,
) -> Sequence[Action]:
    """Delegate safely to ``RollingHeuristic`` when optimization cannot produce a valid action."""
    heuristic = RollingHeuristic()
    actions = heuristic.decide(obs, ctx)
    return tuple(
        cast(Any, replace(cast(Any, a), rationale=f"[{reason}] {a.rationale}")) for a in actions
    )


def _record_alternatives(
    ctx: DecisionContext,
    chosen: _TaskChoice,
    choices: Sequence[_TaskChoice],
) -> None:
    """Record top alternatives in ``ctx.consider`` for auditability and UI inspection."""
    alts = [
        c
        for c in choices
        if c.task_view.task_id != chosen.task_view.task_id
        or c.vehicle_id != chosen.vehicle_id
        or c.charger_id != chosen.charger_id
    ]
    alts.sort(
        key=lambda c: (c.base_score, c.assignment.finish_min, c.vehicle_id, c.task_view.task_id)
    )
    ctx.consider(
        Candidate(chosen.action, chosen.assignment, chosen.base_score),
        *(Candidate(c.action, c.assignment, c.base_score) for c in alts[:8]),
    )


class JointRollingDispatcher:
    """Rolling dispatcher integrating ``ChargingOptimizer`` plugins with fallback & validation."""

    name = "joint_rolling"
    version = "1.0.0"

    def __init__(
        self,
        *,
        charging_algorithm: str = "auto",
        budget_ms: int = DEFAULT_JOINT_BUDGET_MS,
    ) -> None:
        self._charging_algorithm = charging_algorithm
        self._budget_ms = max(50, int(budget_ms))
        self._heuristic = RollingHeuristic()

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        tasks = _joint_waiting_window(obs)
        if not tasks:
            return ()

        vehicles = _select_vehicles(obs)
        if not vehicles:
            return self._heuristic.decide(obs, ctx)

        choices, _refused = _enumerate_choices(obs, ctx, tasks, vehicles)
        if not choices:
            first = tasks[0]
            return (
                GiveUp(
                    first.task_id,
                    "no_feasible_vehicle",
                    f"joint_rolling found no feasible vehicle across {len(tasks)} waiting tasks",
                ),
            )

        preferred_charger_by_vehicle: dict[str, tuple[str, float, float]] = {}
        cfg = _cfg(ctx)
        algo = str(cfg.get("charging_algorithm", self._charging_algorithm))
        budget_ms = int(cfg.get("charging_budget_ms", self._budget_ms))
        problem = _build_charging_problem(
            obs,
            ctx,
            vehicles,
            tasks,
            algorithm=algo,
            time_limit_ms=budget_ms,
        )
        deadline_ts = time.perf_counter() + (budget_ms / 1000.0)
        plan = solve_with_fallback(
            problem,
            algorithm=algo,
            deadline_ts=deadline_ts,
            fallback_chain=DEFAULT_FALLBACK_CHAIN,
        )
        validation = validate_plan(problem, plan)
        used_plugin = "heuristic_fallback"
        if validation.valid and plan.status in {"optimal", "feasible", "fallback"}:
            used_plugin = f"{plan.algorithm.name}:{plan.status}"
            for sess in plan.sessions:
                preferred_charger_by_vehicle[sess.vehicle_id] = (
                    sess.charger_id,
                    float(sess.start_min),
                    float(sess.end_min),
                )

        def _joint_key(c: _TaskChoice) -> tuple[float, float, str, str, str]:
            prio = int(c.task_view.task.priority)
            late_w = float(LATE_BY_PRIORITY.get(prio, 1.0))
            needs_charge = float(obs.vehicles[c.vehicle_id].when_free.soc_pct) <= float(
                obs.vehicles[c.vehicle_id].when_free.vehicle.charge_threshold_pct
            )
            score = (
                late_w * float(c.assignment.tardiness_min) * 25.0
                + WAITED * float(c.assignment.charge_wait_min)
                + USED * float(c.assignment.energy_kwh)
                + 1.5 * c.tou_cost
                + FINISHING * float(c.assignment.finish_min)
                - float(BONUS_BY_PRIORITY.get(prio, 0.0)) * 6.0
            )
            pref = preferred_charger_by_vehicle.get(c.vehicle_id)
            if c.charger_id is not None and pref is not None and c.charger_id == pref[0]:
                score -= 3.0
            elif c.charger_id is None and needs_charge and not c.assignment.on_time:
                score += 5.0
            return (
                round(score, 6),
                float(c.assignment.finish_min),
                c.charger_id or "",
                c.vehicle_id,
                c.task_view.task_id,
            )

        ranked = sorted(choices, key=_joint_key)
        best = ranked[0]

        verified = ctx.preview(best.action)
        if not isinstance(verified, Assignment):
            return self._heuristic.decide(obs, ctx)

        _record_alternatives(ctx, best, choices)
        how = (
            f"via charger {best.charger_id}" + (" (fast safe)" if best.is_fast_charge else "")
            if best.charger_id is not None
            else "direct"
        )
        when = (
            "on time"
            if verified.on_time
            else f"late by {round(float(verified.tardiness_min), 2)} min"
        )
        rationale = (
            f"{best.vehicle_id} takes {best.task_view.task_id} {how} [{used_plugin}]: "
            f"finish {round(float(verified.finish_min), 2)} min ({when}), "
            f"joint score {round(_joint_key(best)[0], 2)}"
        )
        return (
            Assign(
                best.vehicle_id,
                best.task_view.task_id,
                best.charger_id,
                best.action.charge_to_kwh,
                rationale,
            ),
        )


class CpsatRollingDispatcher:
    """Joint rolling-horizon CP-SAT dispatcher with charger no-overlap and strict guardrails."""

    name = "cpsat_rolling"
    version = "1.0.0"

    def __init__(
        self,
        *,
        budget_ms: int = DEFAULT_CPSAT_BUDGET_MS,
        max_tasks: int = MAX_JOINT_TASKS,
    ) -> None:
        self._budget_ms = max(50, int(budget_ms))
        self._max_tasks = max(1, int(max_tasks))
        self._heuristic = RollingHeuristic()

    def _charger_slots_for_vehicle(
        self,
        obs: Observation,
        vehicle_view: VehicleView,
        existing_intervals: Mapping[str, list[tuple[float, float]]],
    ) -> list[_ChargerSlot]:
        """Build candidate standalone charging windows for a vehicle with low/moderate SOC."""
        vf = vehicle_view.when_free
        v = vf.vehicle
        if float(vf.soc_pct) > float(v.charge_threshold_pct) + 15.0:
            return []
        free_from = max(float(obs.moment.now), float(vf.available_from_min))
        target_kwh = float(soc_to_kwh(v.charge_target_pct, v.battery_capacity_kwh))
        cur_kwh = float(soc_to_kwh(vf.soc_pct, v.battery_capacity_kwh))
        need_kwh = target_kwh - cur_kwh
        if need_kwh <= 1.0:
            return []
        slots: list[_ChargerSlot] = []
        for cid in sorted(obs.chargers):
            cview = obs.chargers[cid]
            if cview.status in {ChargerStatus.OUT_OF_SERVICE, ChargerStatus.STALE}:
                continue
            ch = cview.charger
            rate = float(ch.power_kw)
            dur = need_kwh / rate * 60.0
            start = max(free_from, float(cview.busy_until_min))
            for a, b in existing_intervals.get(cid, ()):
                if a < start + dur and b > start:
                    start = max(start, b)
            end = start + dur
            if (
                end <= float(obs.shift.end_min)
                and end <= float(obs.moment.now) + MAX_CP_SAT_HORIZON_MIN
            ):
                tou_cost = _interval_tou_cost(obs, start, end, rate)
                slots.append(
                    _ChargerSlot(
                        charger_id=cid,
                        start_min=start,
                        end_min=end,
                        energy_kwh=need_kwh,
                        tou_cost=tou_cost,
                    )
                )
        return slots

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        t_start = time.perf_counter()
        budget_ms = int(_cfg(ctx).get("cpsat_budget_ms", self._budget_ms))
        deadline_ts = t_start + (budget_ms / 1000.0)

        tasks = _joint_waiting_window(obs)[: self._max_tasks]
        if not tasks:
            return ()

        vehicles = _select_vehicles(obs)
        if not vehicles:
            return self._heuristic.decide(obs, ctx)

        choices, refused = _enumerate_choices(obs, ctx, tasks, vehicles)
        if not choices:
            first = tasks[0]
            looked = refused[first.task_id]
            ctx.consider(*looked)
            return (
                GiveUp(
                    first.task_id,
                    "no_feasible_vehicle",
                    f"cpsat_rolling found no feasible vehicle across {len(tasks)} waiting tasks "
                    f"({len(looked)} refused candidates for {first.task_id})",
                ),
            )

        charger_busy: dict[str, list[tuple[float, float]]] = {}
        for cid, cview in obs.chargers.items():
            intervals: list[tuple[float, float]] = []
            now = float(obs.moment.now)
            if float(cview.busy_until_min) > now + 1e-6:
                intervals.append((now, float(cview.busy_until_min)))
            for res in cview.reservations:
                intervals.append((float(res.window.start_min), float(res.window.end_min)))
            charger_busy[cid] = intervals

        model: Any = cp_model.CpModel()
        now = float(obs.moment.now)

        by_task: dict[str, list[int]] = defaultdict(list)
        by_vehicle: dict[str, list[int]] = defaultdict(list)
        by_charger: dict[str, list[int]] = defaultdict(list)
        cost_terms: list[cp_model.LinearExpr] = []
        x_vars: list[cp_model.IntVar] = []

        for idx, ch in enumerate(choices):
            var = model.NewBoolVar(f"x_{idx}")
            x_vars.append(var)
            by_task[ch.task_view.task_id].append(idx)
            by_vehicle[ch.vehicle_id].append(idx)
            if ch.charger_id is not None:
                by_charger[ch.charger_id].append(idx)

            prio = int(ch.task_view.task.priority)
            late_w = float(LATE_BY_PRIORITY.get(prio, 1.0))
            bonus = float(BONUS_BY_PRIORITY.get(prio, 0.0)) * 80.0
            tardy_cost = round(late_w * float(ch.assignment.tardiness_min) * 500.0)
            wait_cost = round(float(ch.assignment.charge_wait_min) * 12.0)
            energy_cost = round(float(ch.assignment.energy_kwh) * 4.0)
            tou_term = round(ch.tou_cost * 8.0)
            finish_term = round((float(ch.assignment.finish_min) - now) * 3.0)
            prio_term = prio * 120
            fast_adj = -60 if ch.is_fast_charge else 0
            total_c = max(
                0,
                tardy_cost
                + wait_cost
                + energy_cost
                + tou_term
                + finish_term
                + prio_term
                + fast_adj
                - round(bonus),
            )
            cost_terms.append(total_c * var)

        for tv in tasks:
            tid = tv.task_id
            idxs = by_task.get(tid, [])
            served = model.NewBoolVar(f"served_{tid}")
            if idxs:
                model.Add(sum(x_vars[i] for i in idxs) == served)
                # Keep served reward well above single-task cost without drowning out tardiness.
                prio_reward = (4 - int(tv.task.priority)) * 5_000
                cost_terms.append(-prio_reward * served)
            else:
                model.Add(served == 0)

        for _vid, idxs in by_vehicle.items():
            if len(idxs) > 1:
                model.Add(sum(x_vars[i] for i in idxs) <= 1)

        charger_intervals: dict[str, list[cp_model.IntervalVar]] = defaultdict(list)
        for cid, idxs in by_charger.items():
            for a, b in charger_busy.get(cid, ()):
                s_t = max(0, round((a - now) * CP_SAT_TIME_SCALE))
                dur_t = max(1, round((b - a) * CP_SAT_TIME_SCALE))
                charger_intervals[cid].append(
                    model.NewFixedSizeIntervalVar(s_t, dur_t, f"res_{cid}_{s_t}")
                )
            for idx in idxs:
                ch = choices[idx]
                if ch.charge_end_min > ch.charge_start_min + 1e-6:
                    s_t = max(0, round((ch.charge_start_min - now) * CP_SAT_TIME_SCALE))
                    dur_t = max(
                        1, round((ch.charge_end_min - ch.charge_start_min) * CP_SAT_TIME_SCALE)
                    )
                    charger_intervals[cid].append(
                        model.NewOptionalFixedSizeIntervalVar(
                            s_t, dur_t, x_vars[idx], f"chg_{cid}_{idx}"
                        )
                    )

        for vv in vehicles:
            vid = vv.vehicle_id
            slots = self._charger_slots_for_vehicle(obs, vv, charger_busy)
            if not slots:
                continue
            idle_var = model.NewBoolVar(f"idle_{vid}")
            if vid in by_vehicle:
                model.Add(sum(x_vars[i] for i in by_vehicle[vid]) + idle_var <= 1)
            slot_vars: list[cp_model.IntVar] = []
            for s_idx, slot in enumerate(slots):
                sv = model.NewBoolVar(f"pre_{vid}_{s_idx}")
                slot_vars.append(sv)
                s_t = max(0, round((slot.start_min - now) * CP_SAT_TIME_SCALE))
                dur_t = max(1, round((slot.end_min - slot.start_min) * CP_SAT_TIME_SCALE))
                charger_intervals[slot.charger_id].append(
                    model.NewOptionalFixedSizeIntervalVar(s_t, dur_t, sv, f"pre_iv_{vid}_{s_idx}")
                )
                slot_cost = round(slot.tou_cost * 15.0) + round((slot.start_min - now) * 2.0)
                urgency = (
                    400
                    if float(vv.when_free.soc_pct)
                    <= float(vv.when_free.vehicle.charge_threshold_pct)
                    else 80
                )
                cost_terms.append((slot_cost - urgency) * sv)
            if slot_vars:
                model.Add(sum(slot_vars) == idle_var)

        for _cid, ivs in charger_intervals.items():
            if len(ivs) > 1:
                model.AddNoOverlap(ivs)

        model.Minimize(sum(cost_terms))

        rem_s = max(0.02, (deadline_ts - time.perf_counter()) * 0.90)
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = rem_s
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = int(_cfg(ctx).get("seed", ctx.scenario.domain.seed))
        status = solver.Solve(model)

        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return _fallback_decision(obs, ctx, "cpsat_fallback")

        selected_indices = [idx for idx, var in enumerate(x_vars) if solver.Value(var) == 1]
        if not selected_indices:
            return _fallback_decision(obs, ctx, "cpsat_empty_fallback")

        selected_choices = [choices[i] for i in selected_indices]
        selected_choices.sort(
            key=lambda c: (
                int(c.task_view.task.priority),
                float(c.assignment.finish_min),
                c.vehicle_id,
                c.task_view.task_id,
            )
        )
        chosen = selected_choices[0]
        verified = ctx.preview(chosen.action)
        if not isinstance(verified, Assignment):
            return _fallback_decision(obs, ctx, "cpsat_preview_guard")

        _record_alternatives(ctx, chosen, choices)
        how = (
            f"via charger {chosen.charger_id}" + (" (fast safe)" if chosen.is_fast_charge else "")
            if chosen.charger_id is not None
            else "direct"
        )
        when = (
            "on time"
            if verified.on_time
            else f"late by {round(float(verified.tardiness_min), 2)} min"
        )
        status_label = "optimal" if status == cp_model.OPTIMAL else "feasible"
        rationale = (
            f"{chosen.vehicle_id} takes {chosen.task_view.task_id} {how} [cpsat:{status_label}]: "
            f"finish {round(float(verified.finish_min), 2)} min ({when}), "
            f"joint batch {len(selected_choices)}/{len(tasks)} tasks"
        )
        return (
            Assign(
                chosen.vehicle_id,
                chosen.task_view.task_id,
                chosen.charger_id,
                chosen.action.charge_to_kwh,
                rationale,
            ),
        )


def register_charging_policies() -> tuple[str, ...]:
    """Idempotently register ``joint_rolling`` and ``cpsat_rolling`` on ``POLICIES``."""
    registered: list[str] = []
    existing = set(POLICIES.names())
    for cls in (JointRollingDispatcher, CpsatRollingDispatcher):
        if cls.name not in existing:
            POLICIES.register(cls.name)(cls)
            registered.append(cls.name)
    return tuple(registered)


register_charging_policies()

__all__ = [
    "CpsatRollingDispatcher",
    "JointRollingDispatcher",
    "register_charging_policies",
]
