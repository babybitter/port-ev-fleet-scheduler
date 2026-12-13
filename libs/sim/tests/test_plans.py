"""What it takes a vehicle to do a task, worked out by hand beside the tests.

The yard is four nodes in a row (``tests.support.yard``): a hop is one kilometre
and two minutes and costs 2 kilowatt hours empty; a task is 2 kilowatt hours a
kilometre loaded and 1 for ten minutes of handling. A charger delivers a
kilowatt hour a minute. Every number below is worked out from those.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from portev.domain import (
    Kilometres,
    KilowattHours,
    Minutes,
    NoRoute,
    Percent,
    Task,
    TravelMatrix,
    Window,
)
from portev.sim import (
    ChargerRecord,
    Queueing,
    Refused,
    Standing,
    VehicleRecord,
    Way,
    Worked,
    slot,
    work_out,
)
from portev.sim.fleet import NEED_COVERED, TARGET_REACHED, Booking, BookingStatus, Charge
from tests.support.yard import a_task, a_vehicle, yard

SCENARIO = yard(())
"""The yard with nothing to do in it: its ways and its chargers are all the tests need."""
WAYS = SCENARIO.travel


def numbers(found: Worked | Refused) -> dict[str, Any] | str:
    """What a plan comes to, as the numbers a task result is written with, or why there is none."""
    if isinstance(found, Refused):
        return found.reason
    return {
        name: round(value, 9) if isinstance(value, float) else value
        for name, value in found.assignment.to_json().items()
        if name != "charge"
    }


def plan(
    vehicle: VehicleRecord,
    task: Task,
    charger: ChargerRecord | None = None,
    *,
    not_before: float = 0.0,
    charge_to: float | None = None,
    queueing: Queueing = Queueing.TAIL,
    travel: TravelMatrix = WAYS,
) -> Worked | Refused:
    """What `vehicle` comes to in doing `task`.

    From where the vehicle stands and from the minute the run is at.
    """
    return work_out(
        vehicle,
        task,
        travel,
        charger,
        None if charge_to is None else KilowattHours(charge_to),
        not_before=Minutes(not_before),
        queueing=queueing,
    )


def the_charger(charger_id: str = "C2") -> ChargerRecord:
    return ChargerRecord(SCENARIO.chargers[charger_id])


def kept_on(charger: ChargerRecord, *stretches: tuple[str, float, float]) -> None:
    """Promise the charger to vehicles over `stretches`, in the order they are asked for it."""
    for count, (vehicle_id, start, end) in enumerate(stretches, 1):
        charger.bookings.append(
            Booking(
                f"R{count}",
                vehicle_id,
                f"T{count}",
                Window(Minutes(start), Minutes(end)),
                KilowattHours(1.0),
                1,
            )
        )


# --- straight to the task ---------------------------------------------------------------------


def test_a_vehicle_sets_out_in_time_to_arrive_as_the_task_is_released() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))
    task = a_task("T0", "N0", "N3", release_min=10.0)

    found = plan(vehicle, task)

    assert numbers(found) == {
        "vehicle_id": "V1",
        "task_id": "T0",
        "depart_min": 8.0,
        "start_min": 10.0,
        "finish_min": 27.5,
        "soc_before_pct": 60.0,
        "soc_after_pct": 51.0,
        "energy_kwh": 9.0,
        "empty_distance_km": 1.0,
        "on_time": True,
        "tardiness_min": 0.0,
    }
    assert not isinstance(found, Refused)
    assert found.charge is None
    assert found.stood_kwh == 60.0
    assert found.to_origin == Way(
        "N1",
        "N0",
        Minutes(8.0),
        Minutes(10.0),
        Kilometres(1.0),
        Minutes(2.0),
        KilowattHours(2.0),
        60.0,
        58.0,
    )
    # Handling is done at the origin, and costs the battery before the loaded way.
    assert found.loaded == Way(
        "N0",
        "N3",
        Minutes(20.0),
        Minutes(27.5),
        Kilometres(3.0),
        Minutes(7.5),
        KilowattHours(7.0),
        57.0,
        51.0,
    )
    assert found.free == Standing("N3", 51.0, Minutes(27.5))


def test_nothing_is_planned_before_the_minute_the_run_is_at() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))
    task = a_task("T0", "N0", "N3", release_min=10.0)

    found = plan(vehicle, task, not_before=30.0)

    assert not isinstance(found, Refused)
    assert (found.to_origin.depart_min, found.to_origin.arrive_min) == (
        Minutes(30.0),
        Minutes(32.0),
    )
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(32.0),
        Minutes(49.5),
    )


def test_a_vehicle_that_is_busy_until_a_minute_sets_out_no_earlier() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))
    vehicle.when_free = Standing("N1", 44.0, Minutes(40.0))
    task = a_task("T0", "N0", "N3", release_min=10.0)

    found = plan(vehicle, task)

    assert not isinstance(found, Refused)
    # The task is out already: the vehicle sets out as soon as it is free.
    assert (found.to_origin.depart_min, found.to_origin.arrive_min) == (
        Minutes(40.0),
        Minutes(42.0),
    )
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(42.0),
        Minutes(59.5),
    )
    assert found.assignment.soc_before_pct == pytest.approx(Percent(44.0))
    assert found.assignment.soc_after_pct == pytest.approx(Percent(35.0))
    assert found.stood_kwh == 44.0


def test_a_task_from_where_the_vehicle_is_begins_the_minute_it_is_released() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))
    task = a_task("T0", "N1", "N2", release_min=10.0)

    found = plan(vehicle, task)

    assert not isinstance(found, Refused)
    assert found.to_origin.is_nowhere
    assert (found.to_origin.depart_min, found.to_origin.arrive_min) == (
        Minutes(10.0),
        Minutes(10.0),
    )
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(10.0),
        Minutes(22.5),
    )
    assert (found.assignment.energy_kwh, found.assignment.empty_distance_km) == (
        KilowattHours(3.0),
        Kilometres(0.0),
    )
    assert found.free == Standing("N2", 57.0, Minutes(22.5))


def test_a_task_is_late_when_it_is_done_after_its_deadline() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))

    late = plan(vehicle, a_task("T0", "N0", "N3", release_min=10.0, deadline_min=20.0))
    on_time = plan(vehicle, a_task("T1", "N0", "N3", release_min=10.0, deadline_min=27.5))

    assert not isinstance(late, Refused) and not isinstance(on_time, Refused)
    assert (late.assignment.on_time, late.assignment.tardiness_min) == (False, Minutes(7.5))
    assert (on_time.assignment.on_time, on_time.assignment.tardiness_min) == (True, Minutes(0.0))


def test_nothing_is_planned_that_would_end_below_the_reserve() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))

    # Seven kilowatt hours for three hops loaded and the handling: 13% would be left.
    assert plan(vehicle, a_task("T0", "N0", "N3")) == Refused(
        "vehicle V0 would finish task T0 with 13.00% in its battery, below its reserve of 15.00%"
    )
    # The way to the origin alone takes it below.
    vehicle = VehicleRecord.at_start(a_vehicle("V2", "N3", 18.0))
    assert plan(vehicle, a_task("T1", "N0", "N1")) == Refused(
        "vehicle V2 would finish task T1 with 9.00% in its battery, below its reserve of 15.00%"
    )


def test_what_ends_exactly_at_the_reserve_can_be_done() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))

    found = plan(vehicle, a_task("T0", "N0", "N2"))

    assert not isinstance(found, Refused)
    assert found.assignment.soc_after_pct == pytest.approx(vehicle.vehicle.reserve_soc_pct)
    assert found.free.soc_kwh == 15.0


def test_where_no_way_is_known_nothing_can_be_planned() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V1", "N1", 60.0))
    task = a_task("T0", "N0", "N3")

    assert plan(vehicle, task, travel=TravelMatrix(())) == Refused(
        "vehicle V1 cannot do task T0: No way is known from N1 to N0."
    )
    assert plan(vehicle, task, the_charger(), travel=TravelMatrix(())) == Refused(
        "vehicle V1 cannot do task T0: No way is known from N1 to N2."
    )
    with pytest.raises(NoRoute):
        TravelMatrix(()).empty("N1", "N0")


# --- by a charger first ------------------------------------------------------------------------


def test_a_vehicle_is_charged_to_its_target_before_the_task() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    task = a_task("T0", "N2", "N0")

    found = plan(vehicle, task, the_charger("C2"))

    assert numbers(found) == {
        "vehicle_id": "V0",
        "task_id": "T0",
        "depart_min": 0.0,
        "start_min": 68.0,
        "finish_min": 83.0,
        "soc_before_pct": 20.0,
        "soc_after_pct": 75.0,
        "energy_kwh": 9.0,
        "empty_distance_km": 2.0,
        "on_time": True,
        "tardiness_min": 0.0,
    }
    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    # Two hops to the charger, at 2 kilowatt hours a hop: 16% on arriving there.
    assert charge.to_charger == Way(
        "N0",
        "N2",
        Minutes(0.0),
        Minutes(4.0),
        Kilometres(2.0),
        Minutes(4.0),
        KilowattHours(4.0),
        20.0,
        16.0,
    )
    # The charger is free: no waiting; 64 kilowatt hours to the target of 80%, a minute each.
    assert charge.plan.to_json() == {
        "charger_id": "C2",
        "arrive_min": 4.0,
        "start_min": 4.0,
        "end_min": 68.0,
        "wait_min": 0.0,
        "energy_kwh": 64.0,
        "soc_before_pct": 16.0,
        "soc_after_pct": 80.0,
    }
    assert (charge.charged_kwh, charge.ends_with, charge.place) == (80.0, TARGET_REACHED, 1)
    # The charger stands where the task starts: nothing to drive, on from there at 80%.
    assert found.to_origin == Way(
        "N2",
        "N2",
        Minutes(68.0),
        Minutes(68.0),
        Kilometres(0.0),
        Minutes(0.0),
        KilowattHours(0.0),
        80.0,
        80.0,
    )
    assert found.free == Standing("N0", 75.0, Minutes(83.0))


def test_a_vehicle_is_charged_beyond_its_target_to_what_the_task_needs_over_its_reserve() -> None:
    vehicle = VehicleRecord.at_start(
        a_vehicle("V9", "N0", 25.0, reserve=15.0, threshold=15.0, target=20.0)
    )
    # Back from the charger to the origin is 4, the task 7: 11, and the reserve 15: 26%.
    task = a_task("T0", "N0", "N3")

    found = plan(vehicle, task, the_charger("C2"))

    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    assert (charge.charged_kwh, charge.ends_with) == (26.0, NEED_COVERED)
    assert (charge.plan.start_min, charge.plan.end_min, charge.plan.energy_kwh) == (
        Minutes(4.0),
        Minutes(9.0),
        KilowattHours(5.0),
    )
    assert (found.to_origin.depart_min, found.to_origin.arrive_min) == (Minutes(9.0), Minutes(13.0))
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(13.0),
        Minutes(30.5),
    )
    assert found.free.soc_kwh == 15.0


def test_a_level_to_charge_to_may_be_given_and_then_it_is_charged_to_exactly_that() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    task = a_task("T0", "N2", "N0")

    found = plan(vehicle, task, the_charger("C2"), charge_to=50.0)

    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    assert (charge.charged_kwh, charge.ends_with) == (50.0, TARGET_REACHED)
    assert (charge.plan.start_min, charge.plan.end_min) == (Minutes(4.0), Minutes(38.0))
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(38.0),
        Minutes(53.0),
    )
    assert found.free.soc_kwh == 45.0


def test_a_level_to_charge_to_that_leaves_no_room_for_the_task_is_refused() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    task = a_task("T0", "N2", "N0")

    enough = plan(vehicle, task, the_charger("C2"), charge_to=20.0)
    assert not isinstance(enough, Refused)
    assert enough.free.soc_kwh == 15.0
    assert plan(vehicle, task, the_charger("C2"), charge_to=19.0) == Refused(
        "vehicle V0 would finish task T0 with 14.00% in its battery, below its reserve of 15.00%"
    )


def test_charging_to_a_level_the_battery_holds_already_is_not_charging() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    task = a_task("T0", "N2", "N0")
    assert plan(vehicle, task, the_charger("C2"), charge_to=16.0) == Refused(
        "vehicle V0 would reach charger C2 with 16.00% in its battery,"
        " which is the 16.00% it is asked to charge to, or more"
    )
    assert plan(vehicle, task, the_charger("C2"), charge_to=10.0) == Refused(
        "vehicle V0 would reach charger C2 with 16.00% in its battery,"
        " which is the 10.00% it is asked to charge to, or more"
    )
    assert plan(vehicle, task, the_charger("C2"), charge_to=150.0) == Refused(
        "vehicle V0 is asked to charge to 150.0 kilowatt hours, and its battery holds 100.0"
    )


def test_a_task_that_no_charge_could_see_the_vehicle_through_is_refused() -> None:
    # A small battery: 10.8 kilowatt hours in it, of which 1.8 are the reserve.
    vehicle = VehicleRecord.at_start(a_vehicle("V8", "N0", 90.0, capacity=12.0))

    found = plan(vehicle, a_task("T0", "N0", "N3"), the_charger("C2"))

    assert found == Refused(
        "task T0 takes 11.0 kilowatt hours on from charger C2, and with the reserve of vehicle V8"
        " that is more than its battery holds, 12.0"
    )


def test_a_vehicle_that_cannot_reach_the_charger_over_its_reserve_is_refused() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V2", "N3", 18.0))

    assert plan(vehicle, a_task("T0", "N0", "N3"), the_charger("C0")) == Refused(
        "vehicle V2 would reach charger C0 with 12.00% in its battery, below its reserve of 15.00%"
    )


def test_no_charge_is_planned_in_a_stretch_the_charger_is_out_of_service() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    charger = the_charger("C2")
    charger.outages["D1"] = Window(Minutes(0.0), Minutes(480.0))

    assert plan(vehicle, a_task("T0", "N2", "N0"), charger) == Refused(
        "charger C2 has no free stretch of 64.0 minutes for vehicle V0 from 4.0 on,"
        " before it is there until 480.0"
    )


def test_a_charger_that_is_out_in_the_middle_of_the_shift_pushes_the_charge_past_it() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    charger = the_charger("C2")
    charger.outages["D1"] = Window(Minutes(30.0), Minutes(40.0))

    found = plan(vehicle, a_task("T0", "N2", "N0"), charger)

    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    assert (charge.plan.start_min, charge.plan.end_min, charge.plan.wait_min) == (
        Minutes(40.0),
        Minutes(104.0),
        Minutes(36.0),
    )
    assert (found.assignment.start_min, found.assignment.finish_min) == (
        Minutes(104.0),
        Minutes(119.0),
    )


def test_a_vehicle_waits_at_the_tail_for_what_the_charger_is_promised_to() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    charger = the_charger("C2")
    kept_on(charger, ("V5", 10.0, 30.0))

    found = plan(vehicle, a_task("T0", "N2", "N0"), charger)

    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    # It sets out as soon as it is free, and waits at the charger: 30 - 4 minutes.
    assert (charge.to_charger.depart_min, charge.plan.arrive_min) == (Minutes(0.0), Minutes(4.0))
    assert (charge.plan.start_min, charge.plan.end_min, charge.plan.wait_min) == (
        Minutes(30.0),
        Minutes(94.0),
        Minutes(26.0),
    )
    # Behind the one booking kept on the charger.
    assert charge.place == 2
    assert found.to_origin.depart_min == Minutes(94.0)


def test_a_vehicle_charging_first_sets_out_no_earlier_than_the_run_has_come_to() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))

    found = plan(vehicle, a_task("T0", "N2", "N0"), the_charger("C2"), not_before=10.0)

    assert not isinstance(found, Refused)
    charge = found.charge
    assert charge is not None
    assert (charge.to_charger.depart_min, charge.plan.arrive_min) == (Minutes(10.0), Minutes(14.0))
    assert (charge.plan.start_min, charge.plan.end_min) == (Minutes(14.0), Minutes(78.0))


def test_the_plan_is_kept_with_the_work_so_that_its_events_can_be_told_from_it() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))

    found = plan(vehicle, a_task("T0", "N2", "N0"), the_charger("C2"))

    assert not isinstance(found, Refused)
    assert found.assignment.charge is not None
    assert found.charge is not None
    assert found.charge.plan is found.assignment.charge
    assert isinstance(found.charge, Charge)
    assert (found.tag, found.charge.way) == ("", "")


# --- a stretch on a charger --------------------------------------------------------------------


def a_window(found: Window | None) -> tuple[float, float] | None:
    return None if found is None else (found.start_min, found.end_min)


TAIL, EARLIEST = Queueing.TAIL, Queueing.EARLIEST


def test_at_the_tail_a_charge_begins_after_the_last_stretch_kept_whatever_is_free_before() -> None:
    charger = the_charger()
    kept_on(charger, ("V5", 20.0, 30.0), ("V6", 40.0, 50.0))

    assert a_window(slot(charger, Minutes(6.0), Minutes(10.0), TAIL)) == (50.0, 60.0)


def test_at_the_earliest_a_charge_takes_the_first_stretch_nothing_keeps() -> None:
    charger = the_charger()
    kept_on(charger, ("V5", 20.0, 30.0), ("V6", 40.0, 50.0))

    assert a_window(slot(charger, Minutes(6.0), Minutes(10.0), EARLIEST)) == (6.0, 16.0)


def test_at_the_earliest_a_charge_fits_between_two_stretches_kept() -> None:
    charger = the_charger()
    kept_on(charger, ("V5", 10.0, 20.0), ("V6", 30.0, 40.0))

    assert a_window(slot(charger, Minutes(12.0), Minutes(8.0), EARLIEST)) == (20.0, 28.0)


def test_at_the_earliest_a_charge_waits_for_a_stretch_it_would_overlap() -> None:
    charger = the_charger()
    kept_on(charger, ("V5", 5.0, 9.0))

    assert a_window(slot(charger, Minutes(6.0), Minutes(2.0), EARLIEST)) == (9.0, 11.0)


def test_no_charge_is_kept_where_the_charger_is_out_of_service_however_it_is_queued() -> None:
    charger = the_charger()
    charger.outages["D1"] = Window(Minutes(4.0), Minutes(10.0))

    for queueing in (TAIL, EARLIEST):
        assert a_window(slot(charger, Minutes(4.0), Minutes(2.0), queueing)) == (10.0, 12.0), (
            queueing
        )


def test_an_outage_counts_as_a_stretch_kept_and_out_of_order_bookings_are_swept_in_order() -> None:
    charger = the_charger()
    kept_on(charger, ("V6", 40.0, 50.0), ("V5", 12.0, 20.0))
    charger.outages["D1"] = Window(Minutes(5.0), Minutes(8.0))

    # Between the outage and the first booking kept: 8 to 12.
    assert a_window(slot(charger, Minutes(4.0), Minutes(4.0), EARLIEST)) == (8.0, 12.0)
    assert a_window(slot(charger, Minutes(4.0), Minutes(4.0), TAIL)) == (50.0, 54.0)


def test_what_is_over_or_dropped_is_not_stood_in_line_for() -> None:
    charger = the_charger()
    kept_on(charger, ("V5", 0.0, 3.0), ("V6", 100.0, 110.0))
    charger.bookings[1].status = BookingStatus.CANCELLED

    for queueing in (TAIL, EARLIEST):
        assert a_window(slot(charger, Minutes(4.0), Minutes(2.0), queueing)) == (4.0, 6.0), queueing


def test_nothing_is_kept_past_the_minute_the_charger_is_there_until() -> None:
    charger = ChargerRecord(replace(SCENARIO.chargers["C2"], available_to_min=Minutes(15.0)))

    assert a_window(slot(charger, Minutes(9.0), Minutes(6.0), TAIL)) == (9.0, 15.0)
    assert slot(charger, Minutes(10.0), Minutes(6.0), TAIL) is None
    assert slot(charger, Minutes(10.0), Minutes(6.0), EARLIEST) is None


def test_nothing_is_kept_before_the_charger_is_there_from() -> None:
    charger = ChargerRecord(replace(SCENARIO.chargers["C2"], available_from_min=Minutes(10.0)))

    assert a_window(slot(charger, Minutes(4.0), Minutes(2.0), TAIL)) == (10.0, 12.0)
    assert a_window(slot(charger, Minutes(4.0), Minutes(2.0), EARLIEST)) == (10.0, 12.0)


def test_a_charge_is_never_kept_before_the_vehicle_gets_there() -> None:
    charger = the_charger()

    assert a_window(slot(charger, Minutes(60.0), Minutes(5.0), TAIL)) == (60.0, 65.0)
    assert a_window(slot(charger, Minutes(60.0), Minutes(5.0), EARLIEST)) == (60.0, 65.0)
