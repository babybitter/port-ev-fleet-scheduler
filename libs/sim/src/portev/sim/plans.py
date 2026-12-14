"""What it takes a vehicle to do a task, straight or by a charger first.

Ported from the prototype: ``_direct_candidate`` and ``_charge_candidates``
of ``prototype/engine.py``. The minutes and the amounts follow the rules of
the fixed baseline of the data set as they were read off its 1,200 rows
(decision 0018), and the sums are made in the same order, so that the rows come
out the same to their last decimal.

The battery is followed in kilowatt hours, and whether the reserve is kept is
decided by the same arithmetic that is carried forward: what is accepted never
ends below it. A level charged to is the energy of that level, and never the
current energy with something added: the two differ by a rounding, which at a
full battery is more than the battery holds.

A charger is promised by ``slot``: at the tail for the baseline, at the
earliest free stretch for the others; never in a stretch it is out of service.
"""

from __future__ import annotations

from portev.domain import (
    Kilometres,
    KilowattHours,
    Leg,
    Minutes,
    NoRoute,
    Percent,
    Task,
    TravelMatrix,
    Window,
)
from portev.domain.energy import leg_energy_kwh
from portev.domain.trips import departure_for
from portev.sim.actions import Assignment, ChargePlan, Refused
from portev.sim.fleet import (
    NEED_COVERED,
    TARGET_REACHED,
    Charge,
    ChargerRecord,
    Queueing,
    Standing,
    VehicleRecord,
    Way,
    Worked,
)
from portev.sim.observation import Activity, QualityStatus


def work_out(
    vehicle: VehicleRecord,
    task: Task,
    travel: TravelMatrix,
    charger: ChargerRecord | None,
    charge_to_kwh: KilowattHours | None,
    *,
    not_before: Minutes,
    queueing: Queueing,
    travel_multiplier: float = 1.0,
) -> Worked | Refused:
    """What it takes `vehicle`, as it will be when it is free, to do `task`.

    Nothing is planned before `not_before`. By way of `charger` when one is
    named: charged up to `charge_to_kwh`, or, when that is left out, up to
    whichever is more, the level the vehicle is charged to by default or what
    the task needs on top of its reserve.
    """
    if vehicle.quality is not QualityStatus.VALID or vehicle.activity is Activity.QUARANTINED:
        return Refused(f"{vehicle.name} is quarantined for data quality ({vehicle.quality.value})")
    if vehicle.activity is Activity.UNAVAILABLE or vehicle.delayed_until_min is not None:
        return Refused(f"{vehicle.name} is unavailable until {vehicle.delayed_until_min}")
    if charger is not None and charger.is_stale:
        return Refused(f"{charger.name} status is stale and cannot be reserved")
    if charger is None:
        return _straight(vehicle, task, travel, not_before, travel_multiplier)
    return _by_charger(
        vehicle, task, travel, charger, charge_to_kwh, not_before, queueing, travel_multiplier
    )


def slot(
    charger: ChargerRecord, arrival: Minutes, length: Minutes, queueing: Queueing
) -> Window | None:
    """The stretch of `length` minutes kept on `charger` for a vehicle that gets there at `arrival`.

    At the tail it begins after the last stretch kept on the charger. At the
    earliest it begins wherever nothing kept lies in the way. In both it lies
    in no stretch the charger is out of service, and it ends by the minute the
    charger is there until; there is none when no such stretch is left.
    """
    if queueing is Queueing.TAIL:
        begin = max(arrival, charger.busy_until_min(), charger.charger.available_from_min)
        taken = list(charger.outages.values())
    else:
        begin = max(arrival, charger.charger.available_from_min)
        taken = [booking.window for booking in charger.active()]
        taken.extend(charger.outages.values())
    for window in sorted(taken, key=lambda one: (one.start_min, one.end_min)):
        if window.end_min <= begin:
            continue
        if window.start_min >= begin + length:
            break
        begin = window.end_min
    end = Minutes(begin + length)
    if end > charger.charger.available_to_min:
        return None
    return Window(begin, end)


def _scaled_leg(leg: Leg, multiplier: float) -> Leg:
    if multiplier == 1.0:
        return leg
    return Leg(leg.distance_km, Minutes(leg.travel_min * multiplier))


def _straight(
    vehicle: VehicleRecord,
    task: Task,
    travel: TravelMatrix,
    not_before: Minutes,
    travel_multiplier: float = 1.0,
) -> Worked | Refused:
    start = vehicle.when_free
    try:
        leg = _scaled_leg(travel.empty(start.node_id, task.origin_node), travel_multiplier)
        to_origin = _going(
            vehicle,
            start.node_id,
            task.origin_node,
            departure_for(max(start.from_min, not_before), task.release_min, leg.travel_min),
            leg,
            start.soc_kwh,
        )
    except NoRoute as error:
        return Refused(f"{vehicle.name} cannot do {task.name}: {error}")
    return _worked_out(
        vehicle,
        task,
        to_origin,
        None,
        KilowattHours(to_origin.energy_kwh + task.energy_kwh),
        Kilometres(0.0),
        travel_multiplier,
    )


def _by_charger(
    vehicle: VehicleRecord,
    task: Task,
    travel: TravelMatrix,
    charger: ChargerRecord,
    charge_to_kwh: KilowattHours | None,
    not_before: Minutes,
    queueing: Queueing,
    travel_multiplier: float = 1.0,
) -> Worked | Refused:
    who = vehicle.name
    known = vehicle.vehicle
    start = vehicle.when_free
    capacity = known.battery_capacity_kwh
    try:
        # A vehicle that goes to charge sets out as soon as it is free.
        to_charger = _going(
            vehicle,
            start.node_id,
            charger.node_id,
            max(start.from_min, not_before),
            _scaled_leg(travel.empty(start.node_id, charger.node_id), travel_multiplier),
            start.soc_kwh,
        )
        at_charger = to_charger.arrives_with_kwh
        if at_charger < known.reserve_kwh:
            return Refused(_below(who, f"reach {charger.name}", vehicle, at_charger))
        back = _scaled_leg(travel.empty(charger.node_id, task.origin_node), travel_multiplier)
        remaining = KilowattHours(
            leg_energy_kwh(back.distance_km, known.empty_kwh_per_km) + task.energy_kwh
        )
        required = KilowattHours(remaining + known.reserve_kwh)
        if required > capacity:
            return Refused(
                f"{task.name} takes {remaining} kilowatt hours on from {charger.name}, and with"
                f" the reserve of {who} that is more than its battery holds, {capacity}"
            )
        if charge_to_kwh is None:
            charge_to = min(capacity, max(known.target_kwh, required))
            ends_with = NEED_COVERED if required > known.target_kwh else TARGET_REACHED
        else:
            charge_to = charge_to_kwh
            ends_with = TARGET_REACHED
        if charge_to > capacity:
            return Refused(
                f"{who} is asked to charge to {charge_to} kilowatt hours,"
                f" and its battery holds {capacity}"
            )
        added = charge_to - at_charger
        if added <= 0:
            return Refused(
                f"{who} would reach {charger.name} with {_told(vehicle.soc_pct_at(at_charger))}"
                f" in its battery, which is the {_told(vehicle.soc_pct_at(charge_to))}"
                " it is asked to charge to, or more"
            )
        length = charger.charger.minutes_to_deliver(KilowattHours(added))
        kept = slot(charger, to_charger.arrive_min, length, queueing)
        if kept is None:
            return Refused(
                f"{charger.name} has no free stretch of {length} minutes for {who}"
                f" from {to_charger.arrive_min} on, before it is there until"
                f" {charger.charger.available_to_min}"
            )
        to_origin = _going(
            vehicle, charger.node_id, task.origin_node, kept.end_min, back, charge_to
        )
    except NoRoute as error:
        return Refused(f"{who} cannot do {task.name}: {error}")
    position = 1 + sum(
        1
        for booking in charger.active()
        if booking.window.end_min > to_charger.arrive_min
        and booking.window.start_min < kept.start_min
    )
    return _worked_out(
        vehicle,
        task,
        to_origin,
        Charge(
            ChargePlan(
                charger.charger_id,
                to_charger.arrive_min,
                kept.start_min,
                kept.end_min,
                Minutes(kept.start_min - to_charger.arrive_min),
                KilowattHours(added),
                vehicle.soc_pct_at(at_charger),
                vehicle.soc_pct_at(charge_to),
            ),
            to_charger,
            charge_to,
            ends_with,
            position,
            way="",
        ),
        remaining,
        to_charger.distance_km,
        travel_multiplier,
    )


def _worked_out(
    vehicle: VehicleRecord,
    task: Task,
    to_origin: Way,
    charge: Charge | None,
    spent: KilowattHours,
    by_charger_km: Kilometres,
    travel_multiplier: float = 1.0,
) -> Worked | Refused:
    """What is the same straight and by a charger: the task itself, and whether the reserve is kept.

    `spent` is what the task takes out of the battery from where the vehicle
    sets out for the origin: the way there, and the task. With a charge that
    starts from what the charge comes to; without one, from what the vehicle
    has where it stands.
    """
    leaves_with = vehicle.when_free.soc_kwh if charge is None else charge.charged_kwh
    start_min = max(task.release_min, to_origin.arrive_min)
    loaded_travel_min = (
        task.loaded_travel_min
        if travel_multiplier == 1.0
        else Minutes(task.loaded_travel_min * travel_multiplier)
    )
    finish_min = Minutes(start_min + loaded_travel_min + task.handling_min)
    after = leaves_with - spent
    if after < vehicle.vehicle.reserve_kwh:
        return Refused(_below(vehicle.name, f"finish {task.name}", vehicle, after))
    return Worked(
        assignment=Assignment(
            vehicle_id=vehicle.vehicle_id,
            task_id=task.task_id,
            charge=None if charge is None else charge.plan,
            depart_min=(to_origin if charge is None else charge.to_charger).depart_min,
            start_min=start_min,
            finish_min=finish_min,
            soc_before_pct=vehicle.soc_pct_at(vehicle.when_free.soc_kwh),
            soc_after_pct=vehicle.soc_pct_at(after),
            energy_kwh=KilowattHours(
                spent + (0.0 if charge is None else charge.to_charger.energy_kwh)
            ),
            empty_distance_km=Kilometres(to_origin.distance_km + by_charger_km),
            on_time=task.is_on_time_at(finish_min),
            tardiness_min=task.tardiness_at(finish_min),
        ),
        stood_kwh=vehicle.when_free.soc_kwh,
        charge=charge,
        to_origin=to_origin,
        loaded=Way(
            task.origin_node,
            task.destination_node,
            Minutes(start_min + task.handling_min),
            finish_min,
            task.loaded_distance_km,
            loaded_travel_min,
            task.energy_kwh,
            to_origin.arrives_with_kwh - task.handling_energy_kwh,
            after,
        ),
        tag="",
        free=Standing(task.destination_node, after, finish_min),
    )


def _going(
    vehicle: VehicleRecord,
    from_node: str,
    to_node: str,
    depart_min: Minutes,
    leg: Leg,
    leaves_with_kwh: float,
) -> Way:
    """The vehicle going empty from one node to another, with what it has when it sets out."""
    energy_kwh = leg_energy_kwh(leg.distance_km, vehicle.vehicle.empty_kwh_per_km)
    return Way(
        from_node,
        to_node,
        depart_min,
        Minutes(depart_min + leg.travel_min),
        leg.distance_km,
        leg.travel_min,
        energy_kwh,
        leaves_with_kwh,
        leaves_with_kwh - energy_kwh,
    )


def _told(soc_pct: Percent) -> str:
    """A charge of the battery as a reason says it: to two decimals.

    What the arithmetic comes out to carries a rounding in its last place,
    which is nothing to tell of a battery.
    """
    return f"{soc_pct:.2f}%"


def _below(who: str, what: str, vehicle: VehicleRecord, soc_kwh: float) -> str:
    return (
        f"{who} would {what} with {_told(vehicle.soc_pct_at(soc_kwh))} in its battery,"
        f" below its reserve of {_told(vehicle.vehicle.reserve_soc_pct)}"
    )
