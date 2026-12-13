"""Reading the tasks and the charges of a run off what it said.

The runs are on the yard of ``tests.support.yard``, where a hop is one
kilometre, two minutes and two kilowatt hours empty, two and a half minutes
loaded; a task takes ten minutes and one kilowatt hour to handle and two
kilowatt hours a kilometre loaded; a charger delivers a kilowatt hour a
minute; a battery is charged to 80%. Every number is worked out by hand here
before the run is asked for it.
"""

from __future__ import annotations

import pytest
from pytest import approx

from portev.dispatch import FcfsBaseline
from portev.domain import KilowattHours, Kilowatts, Minutes, Percent
from portev.eval import (
    DONE,
    DONE_AFTER_SHIFT,
    LEFT_ALONE,
    ChargeSession,
    WhatCameOfIt,
    keeps_its_reserve,
    read_off,
)
from portev.sim import (
    Dispatcher,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    Event,
    SimScenario,
)
from tests.support.fleet_run import Scripted, load, played_out
from tests.support.yard import a_task, a_vehicle, yard

V1 = a_vehicle("V1", "N1", 60.0)
"""V1 holds 60 kilowatt hours in the middle of the yard: well above its threshold."""


def what_came_of(
    scenario: SimScenario, *at_once: Disturbance, policy: Dispatcher | None = None
) -> WhatCameOfIt:
    """What came of a run on `scenario`, with `at_once` let into it at once.

    The fixed baseline runs it unless another policy is given.
    """
    events = played_out(load(scenario, policy or FcfsBaseline(), seed=scenario.seed), *at_once)
    return read_off(scenario, events)


def outage_on(charger_id: str, from_min: float, until_min: float) -> Disturbance:
    """A charger out from one minute to another."""
    return Disturbance(
        "D1",
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(from_min),
        Minutes(until_min - from_min),
        charger_id,
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


def said(seq: int, type: str, entity: str, **payload: object) -> Event:
    return Event(seq, Minutes(0.0), type, entity, payload)


# --- a task as it comes out of the run ---------------------------------------------------------


def test_a_straight_task_is_read_off_its_events() -> None:
    # V1 sets out at 3 to be at N2 as T0 is released at 5, handles it for ten minutes, and
    # carries it to N3 by 17.5. The way takes 2 kilowatt hours, the task 3.
    came_of = what_came_of(yard((a_task("T0", "N2", "N3", release_min=5.0),), vehicles=(V1,)))

    (task,) = came_of.tasks
    assert task.status == DONE and task.is_done and task.is_done_in_the_shift
    assert (task.scenario_id, task.task_id, task.vehicle_id) == ("YARD", "T0", "V1")
    assert (task.release_min, task.deadline_min) == (5.0, 100.0)
    assert (task.task_start_min, task.task_finish_min) == (5.0, 17.5)
    assert (task.tardiness_min, task.on_time) == (0.0, True)
    assert (task.charger_id, task.charge_wait_min, task.charge_kwh) == (None, 0.0, 0.0)
    assert (task.soc_before_pct, task.soc_after_pct) == approx((60.0, 55.0))
    assert (task.energy_kwh, task.empty_distance_km) == (5.0, 1.0)
    assert task.reserve_kept
    # Two minutes driving empty for the task, twelve and a half on it.
    assert (came_of.sessions, came_of.uncarried_kwh, came_of.working_min) == ((), 0.0, 14.5)
    assert came_of.energy_used_kwh == 5.0


def test_the_way_to_the_charger_is_part_of_the_task() -> None:
    # V0 has 20: it goes one hop to C2 with 18 left, is charged to 80 over 62 minutes, and
    # is at the origin when the charge is over. What it set out with is what it had when
    # given the task.
    came_of = what_came_of(
        yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 20.0),))
    )

    (task,) = came_of.tasks
    assert (task.task_start_min, task.task_finish_min) == (64.0, 76.5)
    assert (task.charger_id, task.charge_wait_min, task.charge_kwh) == ("C2", 0.0, 62.0)
    assert (task.soc_before_pct, task.soc_after_pct) == (20.0, 77.0)
    assert (task.energy_kwh, task.empty_distance_km) == (5.0, 1.0)
    (session,) = came_of.sessions
    assert session == ChargeSession(
        session_id="CS1",
        vehicle_id="V0",
        charger_id="C2",
        arrive_min=Minutes(2.0),
        start_min=Minutes(2.0),
        end_min=Minutes(64.0),
        wait_min=Minutes(0.0),
        energy_kwh=KilowattHours(62.0),
        soc_before_pct=Percent(18.0),
        soc_after_pct=Percent(80.0),
        power_kw=Kilowatts(60.0),
        ended_with="target_reached",
        task_id="T0",
    )
    # Twelve and a half minutes on the task; the way to the charger is not work on it.
    assert came_of.working_min == 12.5


def test_a_late_task_is_as_late_as_the_run_said() -> None:
    came_of = what_came_of(
        yard((a_task("T0", "N2", "N3", release_min=5.0, deadline_min=10.0),), vehicles=(V1,))
    )

    (task,) = came_of.tasks
    assert (task.tardiness_min, task.on_time, task.status) == (7.5, False, DONE)


def test_a_task_done_after_the_shift_is_done_on_paper_and_worked_till_the_shift_end() -> None:
    # The shift ends at 15, as V1 is handling T0. The run says the task is done at 17.5 all
    # the same, and the vehicle worked on it within the shift for ten minutes, no more.
    came_of = what_came_of(
        yard(
            (a_task("T0", "N2", "N3", release_min=5.0),),
            vehicles=(V1,),
            shift_length_min=Minutes(15.0),
        )
    )

    (task,) = came_of.tasks
    assert task.status == DONE_AFTER_SHIFT and task.is_done and not task.is_done_in_the_shift
    assert (task.task_finish_min, task.energy_kwh) == (17.5, 5.0)
    assert came_of.working_min == 12.0


def test_a_task_left_without_a_vehicle_has_nothing_of_a_vehicle() -> None:
    # A battery of 8 kilowatt hours: the task takes 7, and a charger and back takes more still.
    small = a_vehicle("V9", "N0", 90.0, capacity=8.0)
    came_of = what_came_of(yard((a_task("T0", "N0", "N3"),), vehicles=(small,)))

    (task,) = came_of.tasks
    assert task.status == LEFT_ALONE and not task.is_done
    assert task.vehicle_id is None and task.task_start_min is None and task.tardiness_min is None
    assert not task.on_time and task.charger_id is None
    assert (task.charge_wait_min, task.charge_kwh, task.energy_kwh, task.empty_distance_km) == (
        0.0,
        0.0,
        0.0,
        0.0,
    )
    assert task.soc_before_pct is None and task.soc_after_pct is None
    assert came_of.energy_used_kwh == 0.0


def test_a_task_no_policy_ever_gave_is_left_without_one_as_far_as_the_result_goes() -> None:
    came_of = what_came_of(yard((a_task("T0", "N2", "N3"),), vehicles=(V1,)), policy=Scripted({}))

    (task,) = came_of.tasks
    assert task.status == LEFT_ALONE and task.vehicle_id is None


def test_what_was_done_for_a_task_that_never_began_is_the_shift_s() -> None:
    # T0 is released after the shift. V0 goes to C2 for it and is charged from 2 to 64; at
    # the origin, where C2 stands, it waits for a release that does not come within the shift.
    came_of = what_came_of(
        yard(
            (a_task("T0", "N2", "N3", release_min=485.0, deadline_min=600.0),),
            vehicles=(a_vehicle("V0", "N1", 20.0),),
            chargers=(("C2", "N2"),),
        )
    )

    (task,) = came_of.tasks
    assert task.status == LEFT_ALONE and task.vehicle_id is None
    assert (task.energy_kwh, task.empty_distance_km, task.charger_id) == (0.0, 0.0, None)
    assert (task.charge_kwh, task.soc_before_pct) == (0.0, None)
    # The way to the charger was driven, and is nobody's task now.
    assert (came_of.uncarried_kwh, came_of.energy_used_kwh, came_of.working_min) == (
        2.0,
        2.0,
        0.0,
    )
    (session,) = came_of.sessions
    assert (session.charger_id, session.start_min, session.end_min) == ("C2", 2.0, 64.0)
    assert (session.energy_kwh, session.ended_with, session.task_id) == (
        62.0,
        "target_reached",
        None,
    )


def test_a_charge_made_for_a_task_that_never_began_stays_with_the_charge() -> None:
    # As before, but the charger is two hops from the origin: after the charge the vehicle
    # drives there for the task, which says whose the charge was. The task still never began.
    came_of = what_came_of(
        yard(
            (a_task("T0", "N2", "N3", release_min=485.0, deadline_min=600.0),),
            vehicles=(a_vehicle("V0", "N1", 20.0),),
            chargers=(("C0", "N0"),),
        )
    )

    (task,) = came_of.tasks
    assert (task.status, task.charger_id, task.charge_kwh) == (LEFT_ALONE, None, 0.0)
    assert (task.energy_kwh, task.empty_distance_km) == (0.0, 0.0)
    # One hop to the charger and two back to the origin: six kilowatt hours, the shift's.
    assert (came_of.uncarried_kwh, came_of.energy_used_kwh) == (6.0, 6.0)
    assert came_of.working_min == 4.0
    (session,) = came_of.sessions
    assert (session.charger_id, session.start_min, session.end_min) == ("C0", 2.0, 64.0)
    assert (session.energy_kwh, session.task_id) == (62.0, "T0")


def test_a_charge_cut_by_an_outage_is_nobody_s_and_the_task_is_followed_from_its_next_giving() -> (
    None
):
    # V0 has 30 at C2 and charges for T0 from the start of the shift. The charger goes out at
    # 10, when the vehicle has 40: above its threshold, so the task is done straight from
    # where it stands, from 10 to 25.
    came_of = what_came_of(
        yard((a_task("T0", "N2", "N0"),), vehicles=(a_vehicle("V0", "N2", 30.0),)),
        outage_on("C2", 10.0, 50.0),
    )

    (task,) = came_of.tasks
    assert (task.status, task.vehicle_id) == (DONE, "V0")
    assert (task.task_start_min, task.task_finish_min) == (10.0, 25.0)
    assert (task.charger_id, task.charge_kwh) == (None, 0.0)
    assert (task.soc_before_pct, task.soc_after_pct, task.energy_kwh) == (40.0, 35.0, 5.0)
    assert (task.empty_distance_km, task.reserve_kept) == (0.0, True)
    (session,) = came_of.sessions
    assert (session.charger_id, session.start_min, session.end_min) == ("C2", 0.0, 10.0)
    assert (session.energy_kwh, session.soc_before_pct, session.soc_after_pct) == (
        10.0,
        30.0,
        40.0,
    )
    assert (session.ended_with, session.task_id) == ("charger_outage", None)
    assert came_of.uncarried_kwh == 0.0 and came_of.energy_used_kwh == 5.0
    assert came_of.working_min == 15.0


def test_a_way_an_outage_lets_a_vehicle_finish_is_the_shift_s() -> None:
    # V0 sets out for C2 at 0 with 30. C2 goes out at 1, while the vehicle is on its way: the
    # way is kept, the charge is given up, and T0 is given again from where the vehicle will
    # be. At N2 with 28 it is under its threshold, and goes on to C0: there from 6 to 62, then
    # two hops back to N2, and the task from 66 to 78.5.
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 30.0),))
    events = played_out(
        load(scenario, FcfsBaseline(), seed=scenario.seed), outage_on("C2", 1.0, 100.0)
    )

    # The arrival the outage let happen comes after the task was given again.
    of_type = {
        type: [one.seq for one in events if one.type == type]
        for type in ("vehicle.departed", "task.assigned", "vehicle.arrived")
    }
    assert of_type["vehicle.departed"][0] < of_type["task.assigned"][1]
    assert of_type["task.assigned"][1] < of_type["vehicle.arrived"][0]
    assert of_type["vehicle.arrived"][0] < of_type["vehicle.departed"][1]

    came_of = read_off(scenario, events)
    (task,) = came_of.tasks
    assert (task.status, task.task_start_min, task.task_finish_min) == (DONE, 66.0, 78.5)
    assert (task.charger_id, task.charge_kwh) == ("C0", 56.0)
    assert (task.soc_before_pct, task.soc_after_pct) == approx((28.0, 73.0))
    # The way to C0 and the way back are the task's; the hop to C2 was for a giving taken back.
    assert (task.energy_kwh, task.empty_distance_km) == (11.0, 4.0)
    assert came_of.uncarried_kwh == 2.0 and came_of.energy_used_kwh == 13.0
    (session,) = came_of.sessions
    assert (session.charger_id, session.arrive_min, session.start_min, session.end_min) == (
        "C0",
        6.0,
        6.0,
        62.0,
    )
    assert (session.energy_kwh, session.ended_with, session.task_id) == (
        56.0,
        "target_reached",
        "T0",
    )
    # Four minutes driving back for the task, twelve and a half on it.
    assert came_of.working_min == 16.5


def test_how_long_a_vehicle_waited_for_a_charger_is_read_off_its_being_plugged_in() -> None:
    # C0 opens at 6; V0 is there from 2 with 18, waits four minutes, and is charged to 80.
    # The wait is the time between its coming there and its being plugged in.
    came_of = what_came_of(
        yard(
            (a_task("T0", "N2", "N3"),),
            vehicles=(a_vehicle("V0", "N1", 20.0),),
            chargers=(("C0", "N2"),),
            chargers_from={"C0": 6.0},
        )
    )

    (session,) = came_of.sessions
    assert (session.charger_id, session.arrive_min, session.start_min, session.end_min) == (
        "C0",
        2.0,
        6.0,
        68.0,
    )
    assert (session.wait_min, session.energy_kwh) == (4.0, 62.0)
    assert came_of.tasks[0].charge_wait_min == 4.0


def test_two_charges_at_once_are_two_sessions_in_the_order_they_were_plugged_in() -> None:
    came_of = what_came_of(
        yard(
            (a_task("T0", "N0", "N1"), a_task("T1", "N3", "N2")),
            vehicles=(a_vehicle("V0", "N0", 20.0), a_vehicle("V2", "N3", 30.0)),
        )
    )

    # Of all the ways, V2 does T0 and V0 does T1: each sets out for the charger at the
    # other's end of the yard.
    assert [
        (one.session_id, one.vehicle_id, one.charger_id, one.task_id) for one in came_of.sessions
    ] == [
        ("CS1", "V0", "C0", "T1"),
        ("CS2", "V2", "C2", "T0"),
    ]
    assert [(task.task_id, task.vehicle_id) for task in came_of.tasks] == [
        ("T0", "V2"),
        ("T1", "V0"),
    ]


def test_a_charge_cut_by_the_end_of_the_shift_says_so() -> None:
    # The chargers stay on past the end of a shift of 30 minutes. V0 is plugged in at 2 for
    # 62 minutes, and is cut off at 30 with 28 kilowatt hours. The task never began.
    came_of = what_came_of(
        yard(
            (a_task("T0", "N2", "N3"),),
            vehicles=(a_vehicle("V0", "N1", 20.0),),
            shift_length_min=Minutes(30.0),
            chargers_until=Minutes(100.0),
        )
    )

    (session,) = came_of.sessions
    assert (session.charger_id, session.start_min, session.end_min) == ("C2", 2.0, 30.0)
    assert (session.energy_kwh, session.ended_with, session.task_id) == (
        28.0,
        "shift_end",
        None,
    )
    (task,) = came_of.tasks
    assert (task.status, task.charger_id, task.energy_kwh) == (LEFT_ALONE, None, 0.0)
    assert (came_of.uncarried_kwh, came_of.energy_used_kwh) == (2.0, 2.0)


def test_a_charge_still_going_when_the_run_stopped_is_left_open() -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 20.0),))
    engine = load(scenario, FcfsBaseline(), seed=scenario.seed)
    events = [*engine.step_to().events, *engine.step_to(Minutes(10.0)).events]

    came_of = read_off(scenario, events)

    (session,) = came_of.sessions
    assert (session.start_min, session.end_min, session.ended_with) == (2.0, None, None)
    assert (session.energy_kwh, session.soc_after_pct, session.task_id) == (0.0, None, None)
    assert session.to_json()["end_min"] is None


# --- what the events do not say ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "said_what"),
    [
        (
            said(
                1,
                "vehicle.arrived",
                "V1",
                node_id="N1",
                arrive_min=0.0,
                soc_pct=60.0,
                distance_km=0.0,
                task_id="T0",
            ),
            "V1 is said to arrive without having set out",
        ),
        (
            said(
                1,
                "charge.ended",
                "V1",
                charger_id="C0",
                start_min=0.0,
                end_min=1.0,
                energy_kwh=1.0,
                soc_before_pct=20.0,
                soc_after_pct=21.0,
                wait_min=0.0,
                reason="target_reached",
            ),
            "V1 is said to be unplugged without being plugged in",
        ),
        (
            said(1, "vehicle.idle", "V1", node_id="N1", since_min=0.0, soc_pct="low"),
            "an event says 'low' where a number is looked for: soc_pct",
        ),
        (
            said(1, "vehicle.idle", "V1", node_id="N1", since_min=0.0, soc_pct=True),
            "an event says True where a number is looked for: soc_pct",
        ),
        (
            said(1, "vehicle.departed", "V1", purpose=None, soc_pct=60.0, depart_min=0.0),
            "an event says None where a text is looked for: purpose",
        ),
        (
            said(
                1,
                "task.completed",
                "T0",
                vehicle_id="V1",
                start_min=0.0,
                finish_min=12.5,
                deadline_min=100.0,
                tardiness_min=0.0,
                on_time="yes",
                energy_kwh=3.0,
            ),
            "an event says 'yes' of whether T0 is on time",
        ),
    ],
)
def test_what_the_events_do_not_say_is_not_guessed_at(event: Event, said_what: str) -> None:
    scenario = yard((a_task("T0", "N1", "N2"),), vehicles=(V1,))

    with pytest.raises(ValueError) as caught:
        read_off(scenario, (event,))

    assert str(caught.value) == said_what


def test_nothing_is_read_off_a_run_that_said_nothing() -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(V1,))

    came_of = read_off(scenario, ())

    (task,) = came_of.tasks
    assert task.status == LEFT_ALONE
    assert (came_of.sessions, came_of.uncarried_kwh, came_of.working_min) == ((), 0.0, 0.0)
    assert came_of.energy_used_kwh == 0.0


# --- the reserve -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("soc_pct", "kept"), [(None, True), (15.0, True), (14.999999999, True), (14.99, False)]
)
def test_the_reserve_is_read_in_kilowatt_hours_as_it_is_kept(
    soc_pct: float | None, kept: bool
) -> None:
    # An event tells the charge in percentages. Back in kilowatt hours it can be short of
    # the reserve by a rounding of that telling, which is no violation.
    vehicle = a_vehicle("V1", "N1", 60.0)

    assert keeps_its_reserve(vehicle, None if soc_pct is None else Percent(soc_pct)) is kept
