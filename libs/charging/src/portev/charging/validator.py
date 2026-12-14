"""Independent hard-constraint validator for ``ChargingPlan`` objects."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

from portev.charging.metrics import (
    EPS,
    base_load_at,
    booked_load_at,
    effective_charge_rate_kw,
    session_power_kw,
    vehicle_energy_bounds,
)
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Metrics, Session
from portev.contracts.generated.charging_problem_v1 import Charger, Vehicle


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Outcome from independently verifying a ``ChargingPlan`` against a ``ChargingProblem``."""

    valid: bool
    violations: tuple[str, ...]
    reserve_violations: int
    metrics: Metrics


def _check_intervals_disjoint(
    sessions: list[Session],
    charger_id: str,
    violations: list[str],
) -> None:
    ordered = sorted(sessions, key=lambda s: (float(s.start_min), float(s.end_min), s.vehicle_id))
    for prev, cur in pairwise(ordered):
        if float(cur.start_min) < float(prev.end_min) - 1e-4:
            violations.append(
                f"charger {charger_id}: overlapping sessions "
                f"{prev.vehicle_id} [{prev.start_min}, {prev.end_min}] and "
                f"{cur.vehicle_id} [{cur.start_min}, {cur.end_min}]"
            )


def _check_station_capacity(
    problem: ChargingProblem,
    sessions: list[Session],
    violations: list[str],
) -> None:
    h_start = float(problem.horizon.start_min)
    h_end = float(problem.horizon.end_min)
    slot = float(problem.horizon.slot_min)
    pts: set[float] = {h_start, h_end}
    t = h_start
    while t < h_end - EPS:
        pts.add(t)
        t += slot
    for charger in problem.chargers:
        for booking in charger.bookings or ():
            bs = max(h_start, float(booking.start_min))
            be = min(h_end, float(booking.end_min))
            if be - bs > EPS:
                pts.add(bs)
                pts.add(be)
    for session in sessions:
        pts.add(max(h_start, min(h_end, float(session.start_min))))
        pts.add(max(h_start, min(h_end, float(session.end_min))))

    ordered = sorted(pts)
    limit = float(problem.station.max_power_kw)
    for a, b in pairwise(ordered):
        if b - a <= 1e-4:
            continue
        mid = 0.5 * (a + b)
        sess_kw = sum(
            session_power_kw(s) for s in sessions if float(s.start_min) <= mid < float(s.end_min)
        )
        if sess_kw <= 1e-6:
            continue
        total_kw = sess_kw + base_load_at(problem, mid) + booked_load_at(problem, mid)
        if total_kw > limit + 1e-2:
            violations.append(
                f"station {problem.station.station_id}: power {total_kw:.3f} kW > "
                f"max_power_kw {limit:.3f} kW on [{a:.2f}, {b:.2f}]"
            )


def _check_session(
    problem: ChargingProblem,
    session: Session,
    vehicle: Vehicle,
    charger: Charger,
    violations: list[str],
) -> int:
    reserve_viol = 0
    s_min = float(session.start_min)
    e_min = float(session.end_min)
    h_start = float(problem.horizon.start_min)
    h_end = float(problem.horizon.end_min)
    if e_min <= s_min + EPS:
        violations.append(f"{session.vehicle_id}: invalid interval [{s_min}, {e_min}]")
        return reserve_viol
    if s_min < h_start - 1e-4 or e_min > h_end + 1e-4:
        violations.append(
            f"{session.vehicle_id}: session [{s_min}, {e_min}] outside horizon [{h_start}, {h_end}]"
        )
    if vehicle.quality_status != "valid":
        violations.append(
            f"{session.vehicle_id}: quality_status={vehicle.quality_status!r} cannot be scheduled"
        )
    if s_min < float(vehicle.free_from_min) - 1e-4:
        violations.append(
            f"{session.vehicle_id}: start {s_min} before free_from_min {vehicle.free_from_min}"
        )
    if vehicle.free_to_min is not None and e_min > float(vehicle.free_to_min) + 1e-4:
        violations.append(
            f"{session.vehicle_id}: end {e_min} after free_to_min {vehicle.free_to_min}"
        )

    if charger.status != "available":
        violations.append(
            f"{charger.charger_id}: status={charger.status!r} unavailable for {session.vehicle_id}"
        )
    if charger.available_from_min is not None and s_min < float(charger.available_from_min) - 1e-4:
        violations.append(f"{charger.charger_id}: session starts before available_from_min")
    if charger.available_to_min is not None and e_min > float(charger.available_to_min) + 1e-4:
        violations.append(f"{charger.charger_id}: session ends after available_to_min")

    for out in charger.outages or ():
        if min(e_min, float(out.end_min)) - max(s_min, float(out.start_min)) > 1e-4:
            violations.append(
                f"{charger.charger_id}: session [{s_min}, {e_min}] overlaps outage "
                f"[{out.start_min}, {out.end_min}]"
            )
    for book in charger.bookings or ():
        if min(e_min, float(book.end_min)) - max(s_min, float(book.start_min)) > 1e-4:
            violations.append(
                f"{charger.charger_id}: session [{s_min}, {e_min}] overlaps booking "
                f"[{book.start_min}, {book.end_min}]"
            )

    rate_cap = effective_charge_rate_kw(vehicle, charger)
    max_energy = rate_cap * ((e_min - s_min) / 60.0)
    energy = float(session.energy_kwh)
    if energy > max_energy + 1e-2:
        violations.append(
            f"{session.vehicle_id}: energy {energy:.3f} kWh exceeds cap {max_energy:.3f} kWh"
        )

    if abs(float(session.soc_before_pct) - float(vehicle.soc_pct)) > 0.15:
        violations.append(
            f"{session.vehicle_id}: soc_before_pct {session.soc_before_pct} != "
            f"vehicle soc_pct {vehicle.soc_pct}"
        )
    expected_after = float(session.soc_before_pct) + (
        energy / float(vehicle.battery_capacity_kwh) * 100.0
    )
    if abs(float(session.soc_after_pct) - expected_after) > 0.15:
        violations.append(
            f"{session.vehicle_id}: soc_after_pct {session.soc_after_pct} inconsistent with "
            f"soc_before_pct + energy ({expected_after:.2f})"
        )
    if (
        float(session.soc_after_pct)
        > max(float(vehicle.target_soc_pct), float(vehicle.soc_pct)) + 0.05
    ):
        violations.append(
            f"{session.vehicle_id}: soc_after_pct {session.soc_after_pct} exceeds "
            f"target_soc_pct {vehicle.target_soc_pct}"
        )
    if float(session.soc_after_pct) < float(vehicle.reserve_soc_pct) - 1e-2:
        violations.append(
            f"{session.vehicle_id}: soc_after_pct {session.soc_after_pct} below "
            f"reserve_soc_pct {vehicle.reserve_soc_pct}"
        )
        reserve_viol += 1

    bounds = vehicle_energy_bounds(vehicle)
    if bounds.infeasible_reason is None and energy + 1e-2 < bounds.min_kwh:
        violations.append(
            f"{session.vehicle_id}: delivered {energy:.3f} kWh < required {bounds.min_kwh:.3f} kWh"
        )
    return reserve_viol


def validate_plan(problem: ChargingProblem, plan: ChargingPlan) -> ValidationResult:
    """Independently check all hard constraints on ``plan`` against ``problem``."""
    violations: list[str] = []
    if plan.request_id != problem.request_id:
        violations.append(
            f"request_id mismatch: plan has {plan.request_id!r}, problem has {problem.request_id!r}"
        )

    vehicles = {v.vehicle_id: v for v in problem.vehicles}
    chargers = {c.charger_id: c for c in problem.chargers}
    if any(float(val) < -EPS for val in (problem.station.base_load_kw or ())):
        violations.append("station base_load_kw contains negative values")

    seen_vehicles: set[str] = set()
    by_charger: dict[str, list[Session]] = {}
    reserve_violations = 0

    for session in plan.sessions:
        if session.vehicle_id in seen_vehicles:
            violations.append(f"vehicle {session.vehicle_id} assigned multiple sessions")
        seen_vehicles.add(session.vehicle_id)

        vehicle = vehicles.get(session.vehicle_id)
        if vehicle is None:
            violations.append(f"unknown vehicle_id {session.vehicle_id!r}")
            continue
        charger = chargers.get(session.charger_id)
        if charger is None:
            violations.append(f"unknown charger_id {session.charger_id!r}")
            continue

        by_charger.setdefault(session.charger_id, []).append(session)
        reserve_violations += _check_session(problem, session, vehicle, charger, violations)

    for charger_id, ch_sessions in by_charger.items():
        _check_intervals_disjoint(ch_sessions, charger_id, violations)

    _check_station_capacity(problem, list(plan.sessions), violations)

    rejected_ids = {r.vehicle_id for r in plan.rejected}
    for v_id in seen_vehicles & rejected_ids:
        violations.append(f"vehicle {v_id} appears in both sessions and rejected")

    if plan.metrics.reserve_violations != reserve_violations:
        violations.append(
            f"metrics.reserve_violations ({plan.metrics.reserve_violations}) != "
            f"observed ({reserve_violations})"
        )
    if reserve_violations > 0:
        violations.append(f"plan has {reserve_violations} reserve safety violation(s)")

    return ValidationResult(
        valid=not violations,
        violations=tuple(violations),
        reserve_violations=reserve_violations,
        metrics=plan.metrics,
    )
