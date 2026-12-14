"""Shared geometry, energy, tariff, and station-load metrics helpers for charging plugins."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from portev.contracts import ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Load, Metrics, Session
from portev.contracts.generated.charging_problem_v1 import Charger, Horizon, Period, Vehicle

EPS = 1e-6


@dataclass(frozen=True, slots=True)
class EnergyRequirement:
    """Exact feasible energy bounds (kWh) derived from vehicle SOC and task constraints."""

    min_kwh: float
    max_kwh: float
    infeasible_reason: str | None = None


def vehicle_energy_bounds(vehicle: Vehicle) -> EnergyRequirement:
    """Compute required and maximum deliverable energy without exceeding ``target_soc_pct``."""
    cap_kwh = max(
        0.0,
        (vehicle.target_soc_pct - vehicle.soc_pct) / 100.0 * vehicle.battery_capacity_kwh,
    )
    reserve_kwh = max(
        0.0,
        (vehicle.reserve_soc_pct - vehicle.soc_pct) / 100.0 * vehicle.battery_capacity_kwh,
    )
    if vehicle.energy_need_kwh is not None:
        if vehicle.energy_need_kwh > cap_kwh + 1e-4:
            return EnergyRequirement(
                min_kwh=vehicle.energy_need_kwh,
                max_kwh=cap_kwh,
                infeasible_reason="energy_infeasible",
            )
        min_kwh = min(cap_kwh, max(reserve_kwh, vehicle.energy_need_kwh))
        return EnergyRequirement(min_kwh=min_kwh, max_kwh=cap_kwh)
    return EnergyRequirement(min_kwh=cap_kwh, max_kwh=cap_kwh)


def effective_charge_rate_kw(vehicle: Vehicle, charger: Charger) -> float:
    """Rated DC/AC charge power capped by both the charger and vehicle acceptance rate."""
    if vehicle.max_charge_rate_kw is None:
        return float(charger.power_kw)
    return float(min(charger.power_kw, vehicle.max_charge_rate_kw))


def build_slots(horizon: Horizon) -> list[tuple[float, float]]:
    """Partition ``[horizon.start_min, horizon.end_min]`` into slot intervals."""
    slots: list[tuple[float, float]] = []
    cur = float(horizon.start_min)
    end = float(horizon.end_min)
    step = float(horizon.slot_min)
    while cur < end - EPS:
        nxt = min(end, cur + step)
        if nxt - cur > EPS:
            slots.append((cur, nxt))
        cur = nxt
    return slots


def subtract_blocked_windows(
    start_min: float,
    end_min: float,
    blocked: Sequence[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Subtract blocked ``[s, e)`` intervals from ``[start_min, end_min]``."""
    if end_min - start_min <= EPS:
        return []
    merged: list[tuple[float, float]] = []
    for raw_s, raw_e in sorted(blocked):
        s = max(start_min, float(raw_s))
        e = min(end_min, float(raw_e))
        if e - s <= EPS:
            continue
        if merged and s <= merged[-1][1] + EPS:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))

    free: list[tuple[float, float]] = []
    cursor = start_min
    for b_s, b_e in merged:
        if b_s - cursor > EPS:
            free.append((cursor, b_s))
        cursor = max(cursor, b_e)
    if end_min - cursor > EPS:
        free.append((cursor, end_min))
    return free


def charger_blocked_intervals(charger: Charger) -> list[tuple[float, float]]:
    """Return outage and existing-booking windows occupying ``charger``."""
    blocked: list[tuple[float, float]] = []
    for window in charger.outages or ():
        blocked.append((float(window.start_min), float(window.end_min)))
    for booking in charger.bookings or ():
        blocked.append((float(booking.start_min), float(booking.end_min)))
    return blocked


def usable_windows(
    vehicle: Vehicle,
    charger: Charger,
    horizon: Horizon,
) -> list[tuple[float, float]]:
    """Return disjoint time windows where ``vehicle`` can charge on ``charger``."""
    if charger.status != "available":
        return []
    v_start = max(float(horizon.start_min), float(vehicle.free_from_min))
    v_end = (
        float(horizon.end_min)
        if vehicle.free_to_min is None
        else min(float(horizon.end_min), float(vehicle.free_to_min))
    )
    c_start = (
        float(horizon.start_min)
        if charger.available_from_min is None
        else float(charger.available_from_min)
    )
    c_end = (
        float(horizon.end_min)
        if charger.available_to_min is None
        else float(charger.available_to_min)
    )
    lo = max(v_start, c_start)
    hi = min(v_end, c_end)
    return subtract_blocked_windows(lo, hi, charger_blocked_intervals(charger))


def base_load_at(problem: ChargingProblem, t_mid: float) -> float:
    """Return configured background station load (kW) at ``t_mid``."""
    base_list = problem.station.base_load_kw or []
    if not base_list:
        return 0.0
    offset = t_mid - float(problem.horizon.start_min)
    if offset < -EPS:
        return 0.0
    idx = int(max(0.0, offset) // float(problem.horizon.slot_min))
    if 0 <= idx < len(base_list):
        return max(0.0, float(base_list[idx]))
    return 0.0


def booked_load_at(problem: ChargingProblem, t_mid: float) -> float:
    """Return aggregate power (kW) drawn by pre-existing charger bookings at ``t_mid``."""
    total = 0.0
    for charger in problem.chargers:
        if charger.status != "available":
            continue
        for booking in charger.bookings or ():
            if float(booking.start_min) <= t_mid < float(booking.end_min):
                total += float(charger.power_kw)
    return total


def tariff_price_at(tariff: Sequence[Period], t_mid: float) -> float:
    """Look up TOU tariff price (per kWh) covering ``t_mid``."""
    for period in tariff:
        if float(period.start_min) - EPS <= t_mid < float(period.end_min) - EPS:
            return float(period.price_per_kwh)
    for period in tariff:
        if abs(t_mid - float(period.end_min)) <= EPS:
            return float(period.price_per_kwh)
    return 0.0


def interval_energy_cost(
    tariff: Sequence[Period],
    start_min: float,
    end_min: float,
    power_kw: float,
) -> float:
    """Compute exact piecewise TOU cost over ``[start_min, end_min]`` at constant ``power_kw``."""
    if end_min - start_min <= EPS or power_kw <= 0.0:
        return 0.0
    points = {float(start_min), float(end_min)}
    for period in tariff:
        ps = float(period.start_min)
        pe = float(period.end_min)
        if start_min + EPS < ps < end_min - EPS:
            points.add(ps)
        if start_min + EPS < pe < end_min - EPS:
            points.add(pe)
    ordered = sorted(points)
    cost = 0.0
    for a, b in pairwise(ordered):
        if b - a <= EPS:
            continue
        mid = 0.5 * (a + b)
        cost += power_kw * ((b - a) / 60.0) * tariff_price_at(tariff, mid)
    return cost


def session_power_kw(session: Session) -> float:
    """Mean charging power (kW) of a continuous ``Session``."""
    dur_min = float(session.end_min) - float(session.start_min)
    if dur_min <= EPS:
        return 0.0
    return float(session.energy_kwh) / (dur_min / 60.0)


def build_station_load(sessions: Sequence[Session]) -> list[Load]:
    """Build merged piecewise-constant station power intervals for planned ``sessions``."""
    if not sessions:
        return []
    points = sorted(
        {round(float(s.start_min), 6) for s in sessions}
        | {round(float(s.end_min), 6) for s in sessions}
    )
    loads: list[Load] = []
    for a, b in pairwise(points):
        if b - a <= EPS:
            continue
        mid = 0.5 * (a + b)
        power = sum(
            session_power_kw(s)
            for s in sessions
            if float(s.start_min) - EPS <= mid < float(s.end_min) - EPS
        )
        power = round(power, 6)
        if power <= 1e-6:
            continue
        if loads and abs(loads[-1].power_kw - power) <= 1e-4 and abs(loads[-1].end_min - a) <= EPS:
            loads[-1] = Load(start_min=loads[-1].start_min, end_min=b, power_kw=power)
        else:
            loads.append(Load(start_min=a, end_min=b, power_kw=power))
    return loads


def compute_plan_metrics(
    problem: ChargingProblem,
    sessions: Sequence[Session],
    *,
    station_load: Sequence[Load] | None = None,
    reserve_violations: int = 0,
) -> Metrics:
    """Compute canonical ``ChargingPlan.metrics`` identically across every optimizer plugin."""
    load = list(station_load) if station_load is not None else build_station_load(sessions)
    total_energy = round(sum(float(s.energy_kwh) for s in sessions), 4)
    total_cost = round(
        sum(
            interval_energy_cost(
                problem.tariff,
                float(s.start_min),
                float(s.end_min),
                session_power_kw(s),
            )
            for s in sessions
        ),
        4,
    )
    peak_kw = round(max((float(item.power_kw) for item in load), default=0.0), 4)
    total_wait = round(sum(float(s.wait_min) for s in sessions), 4)
    return Metrics(
        total_energy_kwh=total_energy,
        energy_cost=total_cost,
        peak_power_kw=peak_kw,
        total_wait_min=total_wait,
        reserve_violations=max(0, int(reserve_violations)),
    )
