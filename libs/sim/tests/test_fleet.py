from typing import Any

import pytest

from portev.domain import Kilometres, KilowattHours, Minutes, Percent, Window
from portev.persistence.runtime import RESERVATION_STATUSES
from portev.sim import (
    ACTIVITY_RULE,
    STATUS_RULE,
    Booking,
    BookingStatus,
    ChargeLevel,
    ChargerRecord,
    Queueing,
    Standing,
    TaskRecord,
    VehicleRecord,
    Way,
    Worked,
    work_out,
)
from portev.sim.errors import IllegalTransition
from portev.sim.fleet import (
    ARRIVED,
    ARRIVES,
    ASSIGNED,
    BACK,
    BEGUN,
    CARRIES,
    CHARGE_CANCELLED,
    CHARGE_ENDED,
    CHARGE_STARTED,
    CHARGER,
    CHARGER_STALE,
    COMPLETED,
    CRITICAL_WITHIN_PCT,
    DELAYED,
    DEPARTED,
    DONE,
    DONE_AFTER_SHIFT,
    FALLING,
    FREED,
    GIVEN,
    GOES_ON,
    GOES_OUT,
    GOES_UNAVAILABLE,
    IDLE,
    IS_IDLE,
    IS_PLUGGED_IN,
    IS_UNPLUGGED,
    JOINS_THE_QUEUE,
    KEEPS_OUT,
    KNOWN,
    LEAVES_THE_QUEUE,
    LEFT_ALONE,
    OUTAGE,
    QUARANTINES,
    QUEUED,
    RECOVER_STALE,
    RELEASED,
    RELEASED_ANYWAY,
    RESTORED,
    RETURNS,
    SETS_OUT,
    SOC_INVALID,
    STALENS,
    STARTED,
    TAKEN,
    TAKEN_BACK,
    TAKES_UP,
    TASK,
    UNASSIGNED,
    UNASSIGNED_BECAUSE,
    VEHICLE,
    WAITING,
    Step,
    Transitions,
    fallen_to,
    level_of,
)
from portev.sim.observation import Activity, ChargerStatus, TaskStatus
from portev.sim.world import RESERVATION_RULE
from tests.support.yard import FLEET, a_task, a_vehicle, yard

# --- the tables, written down as what they should be ------------------------------------------

A = Activity

HOW_A_VEHICLE_TAKES_AN_EVENT = {
    DEPARTED: {A.IDLE: A.MOVING_EMPTY, A.HANDLING: A.MOVING_LOADED},
    ARRIVED: {A.MOVING_EMPTY: A.IDLE, A.MOVING_LOADED: A.IDLE},
    # The task's events that are the vehicle's doing too.
    STARTED: {A.IDLE: A.HANDLING},
    IDLE: {A.IDLE: A.IDLE, A.UNAVAILABLE: A.IDLE, A.QUARANTINED: A.IDLE},
    DELAYED: {
        A.IDLE: A.UNAVAILABLE,
        A.UNAVAILABLE: A.UNAVAILABLE,
        A.MOVING_EMPTY: A.MOVING_EMPTY,
        A.HANDLING: A.HANDLING,
        A.MOVING_LOADED: A.MOVING_LOADED,
        A.QUEUED: A.QUEUED,
        A.CHARGING: A.CHARGING,
        A.QUARANTINED: A.QUARANTINED,
    },
    SOC_INVALID: {
        A.IDLE: A.QUARANTINED,
        A.QUARANTINED: A.QUARANTINED,
        A.MOVING_EMPTY: A.MOVING_EMPTY,
        A.HANDLING: A.HANDLING,
        A.MOVING_LOADED: A.MOVING_LOADED,
        A.QUEUED: A.QUEUED,
        A.CHARGING: A.CHARGING,
        A.UNAVAILABLE: A.UNAVAILABLE,
    },
    QUEUED: {A.IDLE: A.QUEUED},
    CHARGE_STARTED: {A.QUEUED: A.CHARGING},
    CHARGE_ENDED: {A.CHARGING: A.IDLE},
    # Before it was plugged in: it waits no longer, or goes on to the node it set out for.
    CHARGE_CANCELLED: {A.QUEUED: A.IDLE, A.MOVING_EMPTY: A.MOVING_EMPTY},
}

T = TaskStatus

HOW_A_TASK_TAKES_AN_EVENT = {
    RELEASED: {T.PENDING: T.RELEASED, T.ASSIGNED: T.ASSIGNED, T.UNASSIGNED: T.UNASSIGNED},
    ASSIGNED: {T.PENDING: T.ASSIGNED, T.RELEASED: T.ASSIGNED},
    STARTED: {T.ASSIGNED: T.STARTED},
    COMPLETED: {T.STARTED: T.COMPLETED},
    UNASSIGNED: {T.PENDING: T.UNASSIGNED, T.RELEASED: T.UNASSIGNED},
}

C = ChargerStatus

HOW_A_CHARGER_TAKES_AN_EVENT = {
    CHARGE_STARTED: {C.AVAILABLE: C.OCCUPIED},
    # Also when it went out of service from under the session.
    CHARGE_ENDED: {C.OCCUPIED: C.AVAILABLE, C.OUT_OF_SERVICE: C.OUT_OF_SERVICE},
    OUTAGE: {
        C.AVAILABLE: C.OUT_OF_SERVICE,
        C.OCCUPIED: C.OUT_OF_SERVICE,
        C.STALE: C.OUT_OF_SERVICE,
        C.OUT_OF_SERVICE: C.OUT_OF_SERVICE,
    },
    RESTORED: {C.OUT_OF_SERVICE: C.AVAILABLE, C.STALE: C.AVAILABLE},
    CHARGER_STALE: {
        C.AVAILABLE: C.STALE,
        C.STALE: C.STALE,
        C.OCCUPIED: C.OCCUPIED,
        C.OUT_OF_SERVICE: C.OUT_OF_SERVICE,
    },
}


def assert_the_table(
    table: Transitions[Any],
    kind: str,
    rule: str,
    how: dict[str, dict[Any, Any]],
    states: list[Any],
) -> None:
    """Every event of `how` takes an entity from the states said, and from no others."""
    assert set(table.steps) == set(how)
    assert (table.kind, table.rule) == (kind, rule)
    for event, from_each in how.items():
        for state in states:
            if state in from_each:
                assert table.left_in(state, event, f"{kind} X") == from_each[state]
                continue
            with pytest.raises(IllegalTransition) as refused:
                table.left_in(state, event, f"{kind} X")
            assert (refused.value.entity, refused.value.rule) == (f"{kind} X", rule)
            assert f"it is {state} when {event} happens" in str(refused.value)


def test_a_vehicle_is_taken_from_one_activity_to_another_as_written_down() -> None:
    assert_the_table(VEHICLE, "vehicle", ACTIVITY_RULE, HOW_A_VEHICLE_TAKES_AN_EVENT, list(A))


def test_a_task_is_taken_from_one_status_to_another_as_written_down() -> None:
    assert_the_table(TASK, "task", STATUS_RULE, HOW_A_TASK_TAKES_AN_EVENT, list(T))


def test_a_charger_is_taken_from_one_status_to_another_as_written_down() -> None:
    assert_the_table(CHARGER, "charger", STATUS_RULE, HOW_A_CHARGER_TAKES_AN_EVENT, list(C))


def test_an_event_no_table_knows_is_not_an_event_of_the_machine() -> None:
    with pytest.raises(KeyError):
        VEHICLE.left_in(A.IDLE, "vehicle.flew", "vehicle V0")


def test_the_rules_are_named_once() -> None:
    assert (ACTIVITY_RULE, STATUS_RULE, RESERVATION_RULE) == (
        "activity_transition",
        "status_transition",
        "reservation",
    )


# --- what is refused, and how it is said -------------------------------------------------------


def test_a_refused_transition_says_which_states_could_have_taken_the_event() -> None:
    with pytest.raises(IllegalTransition) as refused:
        VEHICLE.left_in(A.CHARGING, DEPARTED, "vehicle V0")
    assert str(refused.value) == (
        "vehicle V0 breaks activity_transition: it is charging when vehicle.departed happens,"
        " and only a vehicle that is handling or idle can then set out"
    )
    with pytest.raises(IllegalTransition) as refused:
        TASK.left_in(T.COMPLETED, RELEASED, "task T0")
    assert str(refused.value) == (
        "task T0 breaks status_transition: it is completed when task.released happens,"
        " and only a task that is assigned, pending or unassigned_no_feasible_vehicle"
        " can then be released"
    )
    with pytest.raises(IllegalTransition) as refused:
        CHARGER.left_in(C.AVAILABLE, RESTORED, "charger C0")
    assert str(refused.value) == (
        "charger C0 breaks status_transition: it is available when charger.restored happens,"
        " and only a charger that is out_of_service or stale can then come back into service"
    )


def test_an_event_may_say_which_of_its_steps_can_apply() -> None:
    """A task is taken back only by the world itself, which names the one step that is its doing."""
    assert TASK.left_in(T.ASSIGNED, RELEASED, "task T0", TAKEN_BACK) == T.RELEASED
    with pytest.raises(IllegalTransition) as refused:
        TASK.left_in(T.RELEASED, RELEASED, "task T0", TAKEN_BACK)
    assert str(refused.value) == (
        "task T0 breaks status_transition: it is released when task.released happens,"
        " and only a task that is assigned can then be released"
    )


CHANGING = (
    SETS_OUT,
    CARRIES,
    ARRIVES,
    TAKES_UP,
    JOINS_THE_QUEUE,
    IS_PLUGGED_IN,
    IS_UNPLUGGED,
    LEAVES_THE_QUEUE,
    KNOWN,
    GIVEN,
    TAKEN_BACK,
    BEGUN,
    DONE,
    DONE_AFTER_SHIFT,
    LEFT_ALONE,
    TAKEN,
    FREED,
    GOES_OUT,
    BACK,
    RETURNS,
    GOES_UNAVAILABLE,
    QUARANTINES,
    RECOVER_STALE,
    STALENS,
)


def test_a_step_that_only_tells_leaves_the_entity_where_it_is() -> None:
    for step in (IS_IDLE, GOES_ON, KEEPS_OUT, RELEASED_ANYWAY):
        assert step.into is None
    for step in CHANGING:
        assert step.into is not None
    assert Step[Activity].told_when(Activity.MOVING_EMPTY) == GOES_ON
    assert Step[Activity].told_when(Activity.IDLE) == IS_IDLE


def test_no_state_is_in_two_steps_of_one_event() -> None:
    """The first step that fits is the one taken; a state in two of them could be taken two ways."""
    for table in (VEHICLE, TASK, CHARGER):
        for event, (_, steps) in table.steps.items():
            seen = [state for step in steps for state in step.out_of]
            assert len(seen) == len(set(seen)), (table.kind, event)


def test_every_state_an_entity_can_be_in_is_left_somewhere_by_the_steps() -> None:
    """A state no event can take an entity from is a state nothing can happen in."""
    left_by = {
        state for steps in VEHICLE.steps.values() for step in steps[1] for state in step.out_of
    }
    assert left_by == set(A)
    left_by = {state for steps in TASK.steps.values() for step in steps[1] for state in step.out_of}
    assert left_by == set(T) - {T.CANCELLED, T.COMPLETED, T.COMPLETED_AFTER_SHIFT}
    left_by = {
        state for steps in CHARGER.steps.values() for step in steps[1] for state in step.out_of
    }
    assert left_by == set(C)


# --- what is said of a battery ----------------------------------------------------------------


def test_a_battery_is_low_at_its_threshold_and_critical_near_its_reserve() -> None:
    vehicle = a_vehicle("V0", "N0", 50.0)
    critical = [Percent(value) for value in (0.0, 10.0, 14.999, 15.0, 19.999)]
    low = [Percent(value) for value in (20.0, 25.0, 35.0)]
    fine = [Percent(value) for value in (35.001, 60.0, 100.0)]
    assert Percent(5.0) == CRITICAL_WITHIN_PCT
    assert [level_of(soc, vehicle) for soc in critical] == [ChargeLevel.CRITICAL] * 5
    assert [level_of(soc, vehicle) for soc in low] == [ChargeLevel.LOW] * 3
    assert [level_of(soc, vehicle) for soc in fine] == [ChargeLevel.OK] * 3


def test_a_battery_is_said_to_have_fallen_only_when_it_fell_to_a_worse_level() -> None:
    said = ChargeLevel
    assert FALLING == (ChargeLevel.OK, ChargeLevel.LOW, ChargeLevel.CRITICAL)
    assert fallen_to(said.OK, said.OK) is None
    assert fallen_to(said.LOW, said.LOW) is None
    assert fallen_to(said.CRITICAL, said.CRITICAL) is None
    assert fallen_to(said.CRITICAL, said.OK) is None
    assert fallen_to(said.LOW, said.OK) is None
    assert fallen_to(said.CRITICAL, said.LOW) is None
    assert fallen_to(said.OK, said.LOW) == "soc.low"
    assert fallen_to(said.OK, said.CRITICAL) == "soc.critical"
    assert fallen_to(said.LOW, said.CRITICAL) == "soc.critical"


# --- a vehicle as it stands -------------------------------------------------------------------


def test_a_vehicle_starts_where_the_scenario_puts_it_with_what_it_starts_with() -> None:
    known = FLEET[0]
    vehicle = VehicleRecord.at_start(known)

    assert vehicle.vehicle is known
    assert vehicle.activity is A.IDLE
    assert vehicle.stands == vehicle.when_free == Standing("N0", 20.0, Minutes(0.0))
    assert (vehicle.work, vehicle.charger_id, vehicle.task_id) == ([], None, None)
    assert vehicle.quality.value == "valid"
    assert vehicle.level is ChargeLevel.LOW


def test_a_vehicle_that_starts_near_its_reserve_is_said_critical_at_the_start() -> None:
    assert VehicleRecord.at_start(FLEET[2]).level is ChargeLevel.CRITICAL
    assert VehicleRecord.at_start(FLEET[1]).level is ChargeLevel.OK


def test_the_battery_is_told_in_percentages_and_kept_in_kilowatt_hours() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    assert vehicle.soc_pct == Percent(20.0)
    # Told as the arithmetic comes out, with its rounding in the last place,
    # and never rounded across the reserve.
    assert vehicle.soc_pct_at(57.0) == pytest.approx(Percent(57.0))
    assert vehicle.soc_pct_at(15.0) == pytest.approx(vehicle.vehicle.reserve_soc_pct)
    assert vehicle.soc_pct_at(14.999) < vehicle.vehicle.reserve_soc_pct
    assert (vehicle.vehicle_id, vehicle.name) == ("V0", "vehicle V0")


def test_the_state_a_vehicle_is_in_when_it_is_free() -> None:
    vehicle = VehicleRecord.at_start(a_vehicle("V0", "N0", 20.0))
    vehicle.when_free = Standing("N3", 71.0, Minutes(133.4))
    state = vehicle.state_when_free()
    assert state.vehicle is vehicle.vehicle
    assert state.soc_pct == pytest.approx(Percent(71.0))
    assert (state.node_id, state.available_from_min) == ("N3", Minutes(133.4))
    assert vehicle.soc_pct == Percent(20.0)


def test_the_task_of_a_vehicle_is_the_first_it_was_given_and_not_finished() -> None:
    scenario = yard(())
    vehicle = VehicleRecord.at_start(FLEET[1])
    for task_id in ("T0", "T1"):
        given = work_out(
            vehicle,
            a_task(task_id, "N1", "N2"),
            scenario.travel,
            None,
            None,
            not_before=Minutes(0.0),
            queueing=Queueing.TAIL,
        )
        assert isinstance(given, Worked)
        vehicle.work.append(given)
    assert vehicle.task_id == "T0"
    vehicle.work.pop(0)
    assert vehicle.task_id == "T1"
    vehicle.work.pop(0)
    assert vehicle.task_id is None


def test_a_way_that_is_nowhere_is_staying_put() -> None:
    def a_way(to_node: str, km: float, minutes: float) -> Way:
        return Way(
            "N0",
            to_node,
            Minutes(1.0),
            Minutes(1.0 + minutes),
            Kilometres(km),
            Minutes(minutes),
            KilowattHours(2.0 * km),
            20.0,
            20.0 - 2.0 * km,
        )

    staying = a_way("N0", 0.0, 0.0)
    going = a_way("N1", 1.0, 2.0)
    assert staying.is_nowhere
    assert not going.is_nowhere


# --- a charger and what is kept on it ---------------------------------------------------------


def a_booking(booking_id: str, start: float, end: float) -> Booking:
    return Booking(
        booking_id, "V0", "T0", Window(Minutes(start), Minutes(end)), KilowattHours(20.0), 1
    )


def test_a_booking_is_named_as_the_reservation_table_names_it() -> None:
    assert [status.value for status in BookingStatus] == list(RESERVATION_STATUSES)
    assert a_booking("R1", 4.0, 68.0).status is BookingStatus.ACTIVE


def test_what_is_still_kept_on_a_charger_and_how_long_it_is_promised() -> None:
    charger = ChargerRecord(yard(()).chargers["C0"])
    kept = [a_booking("R1", 10.0, 30.0), a_booking("R2", 5.0, 20.0)]
    kept[1].status = BookingStatus.CANCELLED
    charger.bookings.extend(kept)
    assert charger.active() == kept[:1]
    assert charger.busy_until_min() == Minutes(30.0)
    assert (charger.charger_id, charger.name, charger.node_id) == ("C0", "charger C0", "N0")


def test_a_charger_with_nothing_kept_is_free_from_when_it_is_there() -> None:
    charger = ChargerRecord(yard(()).chargers["C0"])
    assert charger.active() == []
    assert charger.status is C.AVAILABLE
    assert charger.busy_until_min() == charger.charger.available_from_min == Minutes(0.0)


def test_a_charger_is_out_of_service_in_the_stretch_of_a_disturbance() -> None:
    charger = ChargerRecord(yard(()).chargers["C0"])
    charger.outages["D01"] = Window(Minutes(10.0), Minutes(20.0))
    assert charger.is_out(Minutes(10.0))
    assert charger.is_out(Minutes(19.0))
    assert not charger.is_out(Minutes(20.0))
    assert not charger.is_out(Minutes(9.0))


def test_a_task_that_can_be_given_is_known_and_given_to_no_vehicle() -> None:
    assert frozenset({T.PENDING, T.RELEASED}) == WAITING
    record = TaskRecord(a_task("T0", "N0", "N1"))
    assert (record.status, record.vehicle_id, record.task_id, record.name) == (
        T.PENDING,
        None,
        "T0",
        "task T0",
    )
    assert (record.planned_start_min, record.planned_finish_min) == (None, None)


def test_why_a_task_may_be_left_without_a_vehicle() -> None:
    assert UNASSIGNED_BECAUSE == (
        "no_feasible_vehicle",
        "preempted",
        "vehicle_unavailable",
        "deadline_passed",
        "cancelled",
    )
