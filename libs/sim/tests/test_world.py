"""What the world of vehicles, tasks and chargers says and keeps as a run goes.

Every chain of events below is worked out by hand from the numbers of the yard
(``tests.support.yard``): a hop is one kilometre, two minutes and two kilowatt
hours empty; a task is two and a half minutes and two kilowatt hours a
kilometre loaded, and one kilowatt hour for ten minutes of handling; a charger
delivers a kilowatt hour a minute.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import pytest

from portev.domain import KilowattHours, Minutes, Percent, Window
from portev.sim import (
    Activity,
    Assign,
    BookingStatus,
    ChargerStatus,
    EventDraft,
    FleetWorld,
    GiveUp,
    Moment,
    Refused,
    SimEngine,
    Standing,
    TaskStatus,
)
from portev.sim.errors import IllegalTransition, SimError
from portev.sim.fleet import CHARGE_ENDED, IDLE
from portev.sim.observation import QualityStatus
from tests.support.fleet_run import GivesToTheFirst, Kept, Scripted, load, played_out, stream
from tests.support.toy_run import RUN
from tests.support.yard import a_task, a_vehicle, yard

V1 = a_vehicle("V1", "N1", 60.0)
"""V1 holds 60 kilowatt hours in the middle of the yard.

Room for a few tasks before it needs a charger.
"""

ONE_STARTING = [(0.0, "run.started", RUN), (0.0, "vehicle.idle", "V1")]
THE_END = [(480.0, "run.finished", RUN)]


def close(given: object, expected: object) -> bool:
    """Equal, with numbers equal to within a rounding of the arithmetic that found them.

    A percentage told is the arithmetic as it came out: 57.99999999999999 is
    58, and is not what a test is about.
    """
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return (
            isinstance(given, (int, float))
            and not isinstance(given, bool)
            and math.isclose(given, expected, rel_tol=0.0, abs_tol=1e-9)
        )
    if isinstance(expected, dict) and isinstance(given, dict):
        return given.keys() == expected.keys() and all(
            close(given[one], expected[one]) for one in expected
        )
    if isinstance(expected, list) and isinstance(given, list):
        return len(given) == len(expected) and all(
            close(have, want) for have, want in zip(given, expected, strict=True)
        )
    return given == expected


def said_close(event: Any, expected: dict[str, object]) -> bool:
    """Whether what `event` says is `expected`, numbers within a rounding."""
    return close(event.payload, expected)


def of_type(events: Sequence[Any], type: str, entity: str | None = None) -> list[Any]:
    """The events of `type`, about `entity` when one is named."""
    return [one for one in events if one.type == type and (entity is None or one.entity == entity)]


def the(events: Sequence[Any], type: str, entity: str | None = None) -> Any:
    """The one event of `type` about `entity`.

    A test that is not sure how many there are is no test.
    """
    found = of_type(events, type, entity)
    assert len(found) == 1, [(one.t, one.type, one.entity) for one in found]
    return found[0]


def telling(type: str, entity: str, t: float = 0.0, **payload: object) -> EventDraft:
    """An event as a test tells it to the world by hand."""
    return EventDraft(Minutes(t), type, entity, payload)


# --- a task done straight ---------------------------------------------------------------------


def test_a_vehicle_goes_empty_to_the_origin_handles_and_carries_the_task() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)), Scripted({1: [Assign("V1", "T0")]})
    )

    events = played_out(engine)

    assert stream(events) == [
        *ONE_STARTING,
        (0.0, "task.released", "T0"),
        (0.0, "task.assigned", "T0"),
        (0.0, "vehicle.departed", "V1"),
        (2.0, "vehicle.arrived", "V1"),
        (2.0, "task.started", "T0"),
        (12.0, "vehicle.departed", "V1"),
        (14.5, "vehicle.arrived", "V1"),
        (14.5, "task.completed", "T0"),
        (14.5, "vehicle.idle", "V1"),
        *THE_END,
    ]


def test_what_is_said_of_a_task_done_straight() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)), Scripted({1: [Assign("V1", "T0")]})
    )

    events = played_out(engine)

    assert the(events, "task.released", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": None,
        "origin_node": "N0",
        "destination_node": "N1",
        "release_min": 0.0,
        "deadline_min": 100.0,
        "priority": 2,
    }
    assert the(events, "task.assigned", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": "V1",
        "plan_id": "P1",
        "plan_version": 1,
        "planned_start_min": 2.0,
        "planned_finish_min": 14.5,
    }
    assert the(events, "task.started", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": "V1",
        "start_min": 2.0,
    }
    assert the(events, "task.completed", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": "V1",
        "start_min": 2.0,
        "finish_min": 14.5,
        "deadline_min": 100.0,
        "tardiness_min": 0.0,
        "on_time": True,
        "energy_kwh": 3.0,
    }


def test_what_is_said_of_the_ways_a_vehicle_goes_for_a_task() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)), Scripted({1: [Assign("V1", "T0")]})
    )

    events = played_out(engine)
    departed = of_type(events, "vehicle.departed", "V1")
    arrived = of_type(events, "vehicle.arrived", "V1")
    idle = of_type(events, "vehicle.idle", "V1")

    assert len(departed) == len(arrived) == 2
    # It goes empty to the origin, with all it has, and arrives with two kilowatt hours less.
    assert close(
        departed[0].payload,
        {
            "vehicle_id": "V1",
            "from_node": "N1",
            "to_node": "N0",
            "path": ["N1", "N0"],
            "purpose": "empty",
            "depart_min": 0.0,
            "arrive_min": 2.0,
            "soc_pct": 60.0,
        },
    )
    assert close(
        arrived[0].payload,
        {
            "vehicle_id": "V1",
            "node_id": "N0",
            "arrive_min": 2.0,
            "soc_pct": 58.0,
            "distance_km": 1.0,
            "task_id": "T0",
        },
    )
    # It carries the task after the handling: one kilowatt hour less again.
    assert close(
        departed[1].payload,
        {
            "vehicle_id": "V1",
            "from_node": "N0",
            "to_node": "N1",
            "path": ["N0", "N1"],
            "purpose": "loaded",
            "depart_min": 12.0,
            "arrive_min": 14.5,
            "soc_pct": 57.0,
        },
    )
    assert close(
        arrived[1].payload,
        {
            "vehicle_id": "V1",
            "node_id": "N1",
            "arrive_min": 14.5,
            "soc_pct": 55.0,
            "distance_km": 1.0,
            "task_id": "T0",
        },
    )
    # Said idle as the run starts, and again when the task is done and nothing else is given.
    assert len(idle) == 2
    assert close(
        idle[0].payload, {"vehicle_id": "V1", "node_id": "N1", "since_min": 0.0, "soc_pct": 60.0}
    )
    assert close(
        idle[1].payload, {"vehicle_id": "V1", "node_id": "N1", "since_min": 14.5, "soc_pct": 55.0}
    )


def test_what_the_world_keeps_of_a_task_done_straight() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)), Scripted({1: [Assign("V1", "T0")]})
    )
    world = engine.world
    assert isinstance(world, FleetWorld)

    played_out(engine)

    vehicle = world.vehicles["V1"]
    assert vehicle.activity is Activity.IDLE
    assert vehicle.stands == Standing("N1", 55.0, Minutes(14.5))
    assert (vehicle.work, vehicle.charger_id, vehicle.task_id, vehicle.on_the_way) == (
        [],
        None,
        None,
        None,
    )
    task = world.tasks["T0"]
    assert task.status is TaskStatus.COMPLETED
    assert (task.vehicle_id, task.planned_start_min, task.planned_finish_min) == (
        "V1",
        Minutes(2.0),
        Minutes(14.5),
    )
    assert (world.now, world.decision, world.bookings) == (Minutes(480.0), 1, 0)
    assert engine.outcome == "completed"


def test_a_task_from_where_the_vehicle_is_begins_at_once_and_no_way_is_told() -> None:
    engine = load(
        yard((a_task("T0", "N1", "N2"),), vehicles=(V1,)), Scripted({1: [Assign("V1", "T0")]})
    )

    events = played_out(engine)

    assert stream(events) == [
        *ONE_STARTING,
        (0.0, "task.released", "T0"),
        (0.0, "task.assigned", "T0"),
        (0.0, "task.started", "T0"),
        (10.0, "vehicle.departed", "V1"),
        (12.5, "vehicle.arrived", "V1"),
        (12.5, "task.completed", "T0"),
        (12.5, "vehicle.idle", "V1"),
        *THE_END,
    ]


def test_a_vehicle_with_a_task_on_hand_sets_out_in_time_to_arrive_as_the_next_is_released() -> None:
    engine = load(
        yard(
            (a_task("T0", "N0", "N1"), a_task("T1", "N0", "N1", release_min=30.0)), vehicles=(V1,)
        ),
        Scripted({1: [Assign("V1", "T0"), Assign("V1", "T1")]}),
    )

    events = played_out(engine)

    assert stream(events) == [
        *ONE_STARTING,
        (0.0, "task.released", "T0"),
        (0.0, "task.assigned", "T0"),
        (0.0, "task.assigned", "T1"),
        (0.0, "vehicle.departed", "V1"),
        (2.0, "vehicle.arrived", "V1"),
        (2.0, "task.started", "T0"),
        (12.0, "vehicle.departed", "V1"),
        (14.5, "vehicle.arrived", "V1"),
        (14.5, "task.completed", "T0"),
        # Two hops' notice is two minutes: it waits where it is until 28, and does
        # not stand waiting at the origin.
        (28.0, "vehicle.departed", "V1"),
        (30.0, "task.released", "T1"),
        (30.0, "vehicle.arrived", "V1"),
        (30.0, "task.started", "T1"),
        (40.0, "vehicle.departed", "V1"),
        (42.5, "vehicle.arrived", "V1"),
        (42.5, "task.completed", "T1"),
        (42.5, "vehicle.idle", "V1"),
        *THE_END,
    ]


def test_a_task_known_before_it_is_released_can_be_given_and_its_release_says_to_whom() -> None:
    engine = load(
        yard(
            (a_task("T0", "N0", "N1", release_min=30.0),), vehicles=(a_vehicle("V1", "N0", 60.0),)
        ),
        Scripted({1: [Assign("V1", "T0")]}),
    )

    events = played_out(engine)

    assert stream(events) == [
        *ONE_STARTING,
        (0.0, "task.assigned", "T0"),
        (30.0, "task.released", "T0"),
        (30.0, "task.started", "T0"),
        (40.0, "vehicle.departed", "V1"),
        (42.5, "vehicle.arrived", "V1"),
        (42.5, "task.completed", "T0"),
        (42.5, "vehicle.idle", "V1"),
        *THE_END,
    ]
    # A vehicle held the task before the release was told of: the release says which.
    assert the(events, "task.released", "T0").payload["vehicle_id"] == "V1"
    assert the(events, "task.assigned", "T0").payload["planned_start_min"] == 30.0


def test_a_task_is_late_when_it_is_done_after_its_deadline() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1", deadline_min=10.0),), vehicles=(V1,)),
        Scripted({1: [Assign("V1", "T0")]}),
    )

    events = played_out(engine)
    done = the(events, "task.completed", "T0")

    assert (done.t, done.payload["finish_min"], done.payload["tardiness_min"]) == (
        Minutes(14.5),
        14.5,
        4.5,
    )
    assert done.payload["on_time"] is False


# --- the battery over a long chain -------------------------------------------------------------


def test_a_vehicle_is_taken_down_to_its_reserve_and_never_below() -> None:
    """Ten tasks for V1, which starts at N3 with 58 kilowatt hours.

    Every task is one hop from N3 to N2, where the charger C2 stands: three
    kilowatt hours, and two more for the way back to N3. The ninth leaves
    exactly the 15 of the reserve, at the charger. The tenth starts there
    and goes two hops to N0, which straight would leave 10: it is done after
    a charge to 80.
    """
    tasks = [a_task(f"T{count}", "N3", "N2") for count in range(9)] + [a_task("T9", "N2", "N0")]
    engine = load(yard(tuple(tasks), vehicles=(a_vehicle("V1", "N3", 58.0),)), GivesToTheFirst())

    events = played_out(engine)
    told = stream(events)

    assert told[:12] == [
        *ONE_STARTING,
        *[(0.0, "task.released", f"T{count}") for count in range(10)],
    ]
    assert told[12:22] == [(0.0, "task.assigned", f"T{count}") for count in range(10)]
    assert told[22:] == [
        # T0: 58 -> 55. Done at 12.5.
        (0.0, "task.started", "T0"),
        (10.0, "vehicle.departed", "V1"),
        (12.5, "vehicle.arrived", "V1"),
        (12.5, "task.completed", "T0"),
        # T1: back at N3 with 53, done with 50.
        (12.5, "vehicle.departed", "V1"),
        (14.5, "vehicle.arrived", "V1"),
        (14.5, "task.started", "T1"),
        (24.5, "vehicle.departed", "V1"),
        (27.0, "vehicle.arrived", "V1"),
        (27.0, "task.completed", "T1"),
        # T2: done with 45. T3: 40.
        (27.0, "vehicle.departed", "V1"),
        (29.0, "vehicle.arrived", "V1"),
        (29.0, "task.started", "T2"),
        (39.0, "vehicle.departed", "V1"),
        (41.5, "vehicle.arrived", "V1"),
        (41.5, "task.completed", "T2"),
        (41.5, "vehicle.departed", "V1"),
        (43.5, "vehicle.arrived", "V1"),
        (43.5, "task.started", "T3"),
        (53.5, "vehicle.departed", "V1"),
        (56.0, "vehicle.arrived", "V1"),
        (56.0, "task.completed", "T3"),
        # T4: done with 35, its threshold: said low, once.
        (56.0, "vehicle.departed", "V1"),
        (58.0, "vehicle.arrived", "V1"),
        (58.0, "task.started", "T4"),
        (68.0, "vehicle.departed", "V1"),
        (70.5, "vehicle.arrived", "V1"),
        (70.5, "soc.low", "V1"),
        (70.5, "task.completed", "T4"),
        # T5: 30. T6: 25.
        (70.5, "vehicle.departed", "V1"),
        (72.5, "vehicle.arrived", "V1"),
        (72.5, "task.started", "T5"),
        (82.5, "vehicle.departed", "V1"),
        (85.0, "vehicle.arrived", "V1"),
        (85.0, "task.completed", "T5"),
        (85.0, "vehicle.departed", "V1"),
        (87.0, "vehicle.arrived", "V1"),
        (87.0, "task.started", "T6"),
        (97.0, "vehicle.departed", "V1"),
        (99.5, "vehicle.arrived", "V1"),
        (99.5, "task.completed", "T6"),
        # T7: back with 23, done with 20. T8: back with 18, said critical, once; done with 15.
        (99.5, "vehicle.departed", "V1"),
        (101.5, "vehicle.arrived", "V1"),
        (101.5, "task.started", "T7"),
        (111.5, "vehicle.departed", "V1"),
        (114.0, "vehicle.arrived", "V1"),
        (114.0, "task.completed", "T7"),
        (114.0, "vehicle.departed", "V1"),
        (116.0, "vehicle.arrived", "V1"),
        (116.0, "soc.critical", "V1"),
        (116.0, "task.started", "T8"),
        (126.0, "vehicle.departed", "V1"),
        (128.5, "vehicle.arrived", "V1"),
        (128.5, "task.completed", "T8"),
        # T9 is two hops from where the vehicle stands, more than the 15 left: charged
        # where it stands from 128.5 to 193.5, and then begun at once.
        (128.5, "charge.queued", "V1"),
        (128.5, "charge.started", "V1"),
        (193.5, "charge.ended", "V1"),
        (193.5, "task.started", "T9"),
        (203.5, "vehicle.departed", "V1"),
        (208.5, "vehicle.arrived", "V1"),
        (208.5, "task.completed", "T9"),
        (208.5, "vehicle.idle", "V1"),
        *THE_END,
    ]

    assert close(the(events, "soc.low", "V1").payload, {"soc_pct": 35.0, "threshold_pct": 35.0})
    assert close(the(events, "soc.critical", "V1").payload, {"soc_pct": 18.0, "reserve_pct": 15.0})
    assert close(
        the(events, "charge.started", "V1").payload,
        {
            "vehicle_id": "V1",
            "charger_id": "C2",
            "start_min": 128.5,
            "wait_min": 0.0,
            "soc_before_pct": 15.0,
            "planned_end_min": 193.5,
        },
    )
    assert close(
        the(events, "charge.ended", "V1").payload,
        {
            "vehicle_id": "V1",
            "charger_id": "C2",
            "start_min": 128.5,
            "end_min": 193.5,
            "energy_kwh": 65.0,
            "soc_before_pct": 15.0,
            "soc_after_pct": 80.0,
            "wait_min": 0.0,
            "reason": "target_reached",
        },
    )
    world = engine.world
    assert isinstance(world, FleetWorld)
    vehicle = world.vehicles["V1"]
    assert vehicle.stands == Standing("N0", 75.0, Minutes(208.5))
    assert vehicle.stands.soc_kwh >= vehicle.vehicle.reserve_kwh
    assert [task.status for task in world.tasks.values()] == [TaskStatus.COMPLETED] * 10
    charger = world.chargers["C2"]
    assert [(one.booking_id, one.status) for one in charger.bookings] == [
        ("R1", BookingStatus.COMPLETED)
    ]
    # Nothing is kept on it any more: it is promised to nobody.
    assert (charger.status, charger.busy_until_min()) == (
        ChargerStatus.AVAILABLE,
        charger.charger.available_from_min,
    )


# --- a task done after a charge ----------------------------------------------------------------

THE_CHARGE_GIVEN = [
    (0.0, "run.started", RUN),
    (0.0, "vehicle.idle", "V0"),
    (0.0, "vehicle.idle", "V1"),
    (0.0, "vehicle.idle", "V2"),
    (0.0, "task.released", "T0"),
    (0.0, "task.assigned", "T0"),
]
THE_CHARGE = [
    (0.0, "vehicle.departed", "V0"),
    (4.0, "vehicle.arrived", "V0"),
    (4.0, "soc.critical", "V0"),
    (4.0, "charge.queued", "V0"),
    (4.0, "charge.started", "V0"),
    (68.0, "charge.ended", "V0"),
]
THE_TASK_AFTER_THE_CHARGE = [
    (68.0, "task.started", "T0"),
    (78.0, "vehicle.departed", "V0"),
    (83.0, "vehicle.arrived", "V0"),
    (83.0, "task.completed", "T0"),
    (83.0, "vehicle.idle", "V0"),
    *THE_END,
]


def charged_task(shift: float = 480.0, chargers_until: float | None = None) -> SimEngine:
    """A run with one task from N2, given to V0 by way of the charger C2 that stands there.

    V0 starts at N0 with 20 kilowatt hours, drives two hops to C2 and arrives
    with 16 at minute 4, and is charged 64 kilowatt hours, to 80, by minute 68.
    """
    return load(
        yard(
            (a_task("T0", "N2", "N0"),),
            shift_length_min=Minutes(shift),
            chargers_until=None if chargers_until is None else Minutes(chargers_until),
        ),
        Scripted({1: [Assign("V0", "T0", "C2")]}),
    )


def test_a_vehicle_drives_to_the_charger_is_charged_to_its_target_and_then_does_the_task() -> None:
    engine = charged_task()

    events = played_out(engine)

    assert stream(events) == [*THE_CHARGE_GIVEN, *THE_CHARGE, *THE_TASK_AFTER_THE_CHARGE]


def test_what_is_said_of_a_charge() -> None:
    engine = charged_task()

    events = played_out(engine)

    assert the(events, "task.assigned", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": "V0",
        "plan_id": "P1",
        "plan_version": 1,
        "planned_start_min": 68.0,
        "planned_finish_min": 83.0,
    }
    departed = of_type(events, "vehicle.departed", "V0")[0]
    assert departed.t == Minutes(0.0)
    assert close(
        departed.payload,
        {
            "vehicle_id": "V0",
            "from_node": "N0",
            "to_node": "N2",
            "path": ["N0", "N1", "N2"],
            "purpose": "to_charger",
            "depart_min": 0.0,
            "arrive_min": 4.0,
            "soc_pct": 20.0,
        },
    )
    assert close(
        of_type(events, "vehicle.arrived", "V0")[0].payload,
        {
            "vehicle_id": "V0",
            "node_id": "N2",
            "arrive_min": 4.0,
            "soc_pct": 16.0,
            "distance_km": 2.0,
            "task_id": "T0",
        },
    )
    # 16 is within five points of the reserve of 15: critical. It was never said low: it began low.
    assert close(the(events, "soc.critical", "V0").payload, {"soc_pct": 16.0, "reserve_pct": 15.0})
    assert the(events, "charge.queued", "V0").payload == {
        "vehicle_id": "V0",
        "charger_id": "C2",
        "queued_at_min": 4.0,
        "queue_position": 1,
    }
    assert close(
        the(events, "charge.started", "V0").payload,
        {
            "vehicle_id": "V0",
            "charger_id": "C2",
            "start_min": 4.0,
            "wait_min": 0.0,
            "soc_before_pct": 16.0,
            "planned_end_min": 68.0,
        },
    )
    assert close(
        the(events, "charge.ended", "V0").payload,
        {
            "vehicle_id": "V0",
            "charger_id": "C2",
            "start_min": 4.0,
            "end_min": 68.0,
            "energy_kwh": 64.0,
            "soc_before_pct": 16.0,
            "soc_after_pct": 80.0,
            "wait_min": 0.0,
            "reason": "target_reached",
        },
    )
    assert the(events, "task.completed", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": "V0",
        "start_min": 68.0,
        "finish_min": 83.0,
        "deadline_min": 100.0,
        "tardiness_min": 0.0,
        "on_time": True,
        "energy_kwh": 5.0,
    }


def test_a_battery_said_critical_is_said_low_again_once_it_has_been_charged() -> None:
    """A battery is said to have fallen to a level once, and not again until it is charged.

    V0 is said critical on arriving at the charger with 16. Charged to 38 only,
    it comes to the origin of its task two hops on with 34: low, and said so
    now that it has been charged.
    """
    engine = load(
        yard((a_task("T0", "N0", "N1"),)),
        Scripted({1: [Assign("V0", "T0", "C2", charge_to_kwh=KilowattHours(38.0))]}),
    )

    events = played_out(engine)

    assert stream(events)[6:] == [
        (0.0, "vehicle.departed", "V0"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "charge.queued", "V0"),
        (4.0, "charge.started", "V0"),
        (26.0, "charge.ended", "V0"),
        (26.0, "vehicle.departed", "V0"),
        (30.0, "vehicle.arrived", "V0"),
        (30.0, "soc.low", "V0"),
        (30.0, "task.started", "T0"),
        (40.0, "vehicle.departed", "V0"),
        (42.5, "vehicle.arrived", "V0"),
        (42.5, "task.completed", "T0"),
        (42.5, "vehicle.idle", "V0"),
        (480.0, "run.finished", RUN),
    ]
    assert close(the(events, "soc.low", "V0").payload, {"soc_pct": 34.0, "threshold_pct": 35.0})


def test_what_the_world_keeps_while_the_vehicle_is_on_its_way_to_the_charger() -> None:
    engine = charged_task()
    world = engine.world
    assert isinstance(world, FleetWorld)

    engine.step_to()

    vehicle = world.vehicles["V0"]
    # The charge and the task are planned whole: the vehicle is spoken for until 83.
    # The step ended where the policy was asked; the vehicle sets out in the step after.
    assert vehicle.activity is Activity.IDLE
    assert vehicle.stands == Standing("N0", 20.0, Minutes(0.0))
    assert vehicle.when_free == Standing("N0", 75.0, Minutes(83.0))
    assert (vehicle.task_id, vehicle.charger_id, vehicle.on_the_way) == ("T0", "C2", None)
    assert len(vehicle.work) == 1
    charge = vehicle.work[0].charge
    assert charge is not None
    assert (charge.plan.start_min, charge.plan.end_min, charge.charged_kwh) == (
        Minutes(4.0),
        Minutes(68.0),
        80.0,
    )
    assert (charge.place, charge.ends_with) == (1, "target_reached")
    # The way to the charger is labelled apart from the rest of the assignment.
    assert charge.way != vehicle.work[0].tag
    charger = world.chargers["C2"]
    assert charger.status is ChargerStatus.AVAILABLE
    assert charger.busy_until_min() == Minutes(68.0)
    assert [
        (one.booking_id, one.vehicle_id, one.task_id, one.window, one.energy_kwh)
        for one in charger.active()
    ] == [("R1", "V0", "T0", Window(Minutes(4.0), Minutes(68.0)), KilowattHours(64.0))]


def test_what_the_world_keeps_while_the_vehicle_is_charged_and_once_it_is_done() -> None:
    engine = charged_task()
    world = engine.world
    assert isinstance(world, FleetWorld)
    vehicle = world.vehicles["V0"]
    charger = world.chargers["C2"]

    engine.step_to()
    engine.step_to(Minutes(30.0), stop_at_decision_point=False)

    assert vehicle.activity is Activity.CHARGING
    assert vehicle.stands == Standing("N2", 16.0, Minutes(4.0))
    assert vehicle.charger_id == "C2"
    assert charger.status is ChargerStatus.OCCUPIED
    assert charger.bookings[0].status is BookingStatus.ACTIVE
    assert world.tasks["T0"].status is TaskStatus.ASSIGNED

    to_the_end_of(engine)

    assert vehicle.activity is Activity.IDLE
    assert vehicle.stands == Standing("N0", 75.0, Minutes(83.0))
    assert (vehicle.work, vehicle.charger_id) == ([], None)
    assert charger.status is ChargerStatus.AVAILABLE
    assert charger.bookings[0].status is BookingStatus.COMPLETED
    assert world.tasks["T0"].status is TaskStatus.COMPLETED


def to_the_end_of(engine: SimEngine) -> None:
    """Step a run on from where it stands to the end of its shift."""
    for _ in range(1000):
        if engine.step_to().finished:
            return
    raise AssertionError("the run did not come to the end of its shift")


def test_a_charger_is_freed_before_it_is_taken_at_the_same_minute() -> None:
    """V0 charges from 4 to 68; V3 waits for the same charger from the start.

    V3 is plugged in at 68.
    """
    engine = load(
        yard(
            (a_task("T0", "N2", "N0"), a_task("T1", "N2", "N1")),
            vehicles=(a_vehicle("V0", "N0", 20.0), a_vehicle("V3", "N2", 16.0)),
            chargers=(("C2", "N2"),),
        ),
        Scripted({1: [Assign("V0", "T0", "C2"), Assign("V3", "T1", "C2")]}),
    )
    world = engine.world
    assert isinstance(world, FleetWorld)

    events = played_out(engine)

    assert stream(events) == [
        (0.0, "run.started", RUN),
        (0.0, "vehicle.idle", "V0"),
        (0.0, "vehicle.idle", "V3"),
        (0.0, "task.released", "T0"),
        (0.0, "task.released", "T1"),
        (0.0, "task.assigned", "T0"),
        (0.0, "task.assigned", "T1"),
        (0.0, "vehicle.departed", "V0"),
        # V3 stands at the charger with 16, and cannot do its task straight: it waits its turn.
        (0.0, "charge.queued", "V3"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "charge.queued", "V0"),
        (4.0, "charge.started", "V0"),
        (68.0, "charge.ended", "V0"),
        (68.0, "task.started", "T0"),
        (68.0, "charge.started", "V3"),
        (78.0, "vehicle.departed", "V0"),
        (83.0, "vehicle.arrived", "V0"),
        (83.0, "task.completed", "T0"),
        (83.0, "vehicle.idle", "V0"),
        (132.0, "charge.ended", "V3"),
        (132.0, "task.started", "T1"),
        (142.0, "vehicle.departed", "V3"),
        (144.5, "vehicle.arrived", "V3"),
        (144.5, "task.completed", "T1"),
        (144.5, "vehicle.idle", "V3"),
        *THE_END,
    ]
    assert the(events, "charge.queued", "V3").payload == {
        "vehicle_id": "V3",
        "charger_id": "C2",
        "queued_at_min": 0.0,
        "queue_position": 2,
    }
    started = the(events, "charge.started", "V3")
    assert (started.payload["start_min"], started.payload["wait_min"]) == (68.0, 68.0)
    done = the(events, "task.completed", "T1")
    assert (done.payload["tardiness_min"], done.payload["on_time"]) == (44.5, False)
    # With nothing left to happen the run is over, and the charger is free.
    charger = world.chargers["C2"]
    assert charger.status is ChargerStatus.AVAILABLE
    assert [one.status for one in charger.bookings] == [
        BookingStatus.COMPLETED,
        BookingStatus.COMPLETED,
    ]
    assert world.vehicles["V3"].activity is Activity.IDLE
    assert world.vehicles["V3"].stands == Standing("N1", 77.0, Minutes(144.5))


# --- what a policy is shown --------------------------------------------------------------------


def test_a_policy_is_shown_the_vehicles_as_they_will_be_free_the_chargers_and_the_tasks() -> None:
    engine = charged_task()
    world = engine.world
    assert isinstance(world, FleetWorld)
    engine.step_to()

    seen = world.observe(Moment(Minutes(0.0), 1, "task.released"))

    assert (seen.now, seen.moment.decision, seen.scenario_id) == (Minutes(0.0), 1, "YARD")
    assert list(seen.vehicles) == ["V0", "V1", "V2"]
    v0 = seen.vehicles["V0"]
    assert v0.vehicle_id == "V0"
    assert v0.activity is Activity.IDLE
    assert (v0.task_id, v0.node_id, v0.soc_pct, v0.quality) == (
        "T0",
        "N0",
        Percent(20.0),
        QualityStatus.VALID,
    )
    # Where it will be when it is free, with what, free from when.
    assert v0.when_free.node_id == "N0"
    assert v0.when_free.soc_pct == pytest.approx(Percent(75.0))
    assert v0.free_from_min == Minutes(83.0)
    assert seen.vehicles["V1"].free_from_min == Minutes(0.0)
    c2 = seen.chargers["C2"]
    assert (c2.charger_id, c2.status, c2.busy_until_min) == (
        "C2",
        ChargerStatus.AVAILABLE,
        Minutes(68.0),
    )
    assert [(one.vehicle_id, one.window, one.energy_kwh) for one in c2.reservations] == [
        ("V0", Window(Minutes(4.0), Minutes(68.0)), KilowattHours(64.0))
    ]
    assert c2.outages == ()
    assert seen.chargers["C0"].reservations == ()
    task = seen.tasks["T0"]
    assert task.status is TaskStatus.ASSIGNED
    assert (task.vehicle_id, task.planned_start_min, task.planned_finish_min) == (
        "V0",
        Minutes(68.0),
        Minutes(83.0),
    )
    assert seen.disturbances == ()


# --- a task left without a vehicle -------------------------------------------------------------


def test_a_task_is_left_without_a_vehicle_and_can_be_given_to_none_after() -> None:
    engine = load(
        yard((a_task("T0", "N0", "N1"),)),
        Scripted({1: [GiveUp("T0", "no_feasible_vehicle", "nothing near")]}),
    )
    world = engine.world
    assert isinstance(world, FleetWorld)

    events = played_out(engine)

    assert stream(events) == [
        (0.0, "run.started", RUN),
        (0.0, "vehicle.idle", "V0"),
        (0.0, "vehicle.idle", "V1"),
        (0.0, "vehicle.idle", "V2"),
        (0.0, "task.released", "T0"),
        (0.0, "task.unassigned", "T0"),
        *THE_END,
    ]
    assert the(events, "task.unassigned", "T0").payload == {
        "task_id": "T0",
        "vehicle_id": None,
        "reason": "no_feasible_vehicle",
    }
    assert (world.tasks["T0"].status, world.tasks["T0"].vehicle_id) == (TaskStatus.UNASSIGNED, None)


def test_a_task_no_vehicle_can_do_is_left_alone_by_a_policy() -> None:
    # A battery of 8 kilowatt hours: the task takes 7, and 1.2 stay in reserve.
    small = a_vehicle("V9", "N0", 90.0, capacity=8.0)
    engine = load(yard((a_task("T0", "N0", "N3"),), vehicles=(small,)), GivesToTheFirst())

    events = played_out(engine)

    assert [one.type for one in events] == [
        "run.started",
        "vehicle.idle",
        "task.released",
        "task.unassigned",
        "run.finished",
    ]


# --- what is refused changes nothing -----------------------------------------------------------


def test_what_cannot_be_done_says_why() -> None:
    world = FleetWorld(yard((a_task("T0", "N0", "N1"), a_task("T1", "N2", "N0"))))
    line = Kept()

    assert world.commit(Assign("VX", "T0"), line) == Refused("scenario YARD has no vehicle VX")
    assert world.commit(Assign("V0", "TX"), line) == Refused("scenario YARD has no task TX")
    assert world.commit(Assign("V0", "T1", "CX"), line) == Refused(
        "scenario YARD has no charger CX"
    )
    assert world.commit(Assign("VX", "TX", "CX"), line) == Refused(
        "scenario YARD has no vehicle VX, no task TX, no charger CX"
    )
    assert world.commit(GiveUp("TX", "no_feasible_vehicle"), line) == Refused(
        "scenario YARD has no task TX"
    )
    assert world.commit(GiveUp("T0", "because"), line) == Refused(
        "'because' is not a reason to leave a task without a vehicle;"
        " it is one of no_feasible_vehicle, preempted, vehicle_unavailable, deadline_passed,"
        " cancelled"
    )
    # V0 has 20 at N0: at N2 it would have 16, and the task would leave it 11.
    assert world.commit(Assign("V0", "T1"), line) == Refused(
        "vehicle V0 would finish task T1 with 11.00% in its battery, below its reserve of 15.00%"
    )
    # Once given, a task is not waiting to be given, nor to be left.
    assert world.commit(Assign("V1", "T0"), line) is not None
    assert world.commit(Assign("V1", "T0"), line) == Refused(
        "task T0 is assigned and is not waiting to be given"
    )
    assert world.commit(GiveUp("T0", "cancelled"), line) == Refused(
        "task T0 is assigned and is not waiting to be given"
    )
    assert world.commit(Assign("V2", "T0"), line) == Refused(
        "task T0 is assigned and is not waiting to be given"
    )


def test_what_is_refused_leaves_the_world_as_it_was() -> None:
    world = FleetWorld(yard((a_task("T0", "N0", "N1"), a_task("T1", "N2", "N0"))))
    line = Kept()
    before = world.to_json()

    refused = [
        world.commit(Assign("VX", "T0"), line),
        world.commit(Assign("V0", "T1"), line),
        world.commit(Assign("V0", "T1", "C9"), line),
        world.commit(GiveUp("T0", "because"), line),
        world.commit(GiveUp("TX", "cancelled"), line),
    ]

    assert all(isinstance(one, Refused) for one in refused)
    assert world.to_json() == before
    assert (line.said, line.queue, line.dropped, line.labels) == ([], [], [], 0)
    # Asking what would come of something is not doing it: neither a refusal nor a word is said.
    assert isinstance(world.preview(Assign("V0", "T1")), Refused)
    assert not isinstance(world.preview(Assign("V1", "T0")), Refused)
    assert world.preview(GiveUp("T0", "cancelled")) is None
    assert isinstance(world.preview(GiveUp("T0", "because")), Refused)
    assert world.to_json() == before
    assert world.tasks["T0"].status is TaskStatus.PENDING


def test_an_action_of_a_kind_the_world_cannot_do_is_refused() -> None:
    class Fly:
        """An action of a kind this world knows nothing of."""

        kind = "fly"
        task_id = None
        vehicle_id = None
        charger_id = None
        rationale = ""

        def to_json(self) -> dict[str, object]:
            return {"kind": "fly"}

    world = FleetWorld(yard(()))
    line = Kept()

    refused = world.commit(Fly(), line)  # type: ignore[arg-type]

    assert refused == Refused(
        "this world cannot fly: it gives a task to a vehicle, or leaves a task without one"
    )
    assert (line.said, line.queue) == ([], [])


def test_what_is_said_and_put_on_the_queue_as_the_run_starts_and_a_task_is_given() -> None:
    world = FleetWorld(yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)))
    line = Kept()

    world.start(line)
    world.advance(telling("task.released", "T0"), line)
    assert world.commit(Assign("V1", "T0"), line) is not None

    placed = [(draft.t, draft.type, draft.entity, order, tag) for draft, order, tag in line.queue]
    assert placed == [
        (Minutes(0.0), "vehicle.idle", "V1", 0, None),
        (Minutes(0.0), "task.released", "T0", 0, "release:T0"),
        (Minutes(0.0), "vehicle.departed", "V1", 0, "a1"),
        (Minutes(2.0), "vehicle.arrived", "V1", 0, "a1"),
        (Minutes(2.0), "task.started", "T0", 0, "a1"),
        (Minutes(12.0), "vehicle.departed", "V1", 0, "a1"),
        (Minutes(14.5), "vehicle.arrived", "V1", 0, "a1"),
        (Minutes(14.5), "task.completed", "T0", 0, "a1"),
    ]
    assert [(draft.type, draft.entity) for draft in line.said] == [("task.assigned", "T0")]


def test_what_is_put_on_the_queue_when_a_charge_comes_first() -> None:
    world = FleetWorld(yard((a_task("T0", "N2", "N0"),)))
    line = Kept()
    world.start(line)
    world.advance(telling("task.released", "T0"), line)

    assert world.commit(Assign("V0", "T0", "C2"), line) is not None

    # The way to the charger is under a label of its own. The charge is taken after anything
    # else of its minute, and freed before anything else of its minute.
    placed = [(draft.t, draft.type, draft.entity, order, tag) for draft, order, tag in line.queue]
    assert placed[4:] == [
        (Minutes(0.0), "vehicle.departed", "V0", 0, "a2"),
        (Minutes(4.0), "vehicle.arrived", "V0", 0, "a2"),
        (Minutes(4.0), "charge.queued", "V0", 0, "a1"),
        (Minutes(4.0), "charge.started", "V0", 1, "a1"),
        (Minutes(68.0), "charge.ended", "V0", -1, "a1"),
        (Minutes(68.0), "task.started", "T0", 0, "a1"),
        (Minutes(78.0), "vehicle.departed", "V0", 0, "a1"),
        (Minutes(83.0), "vehicle.arrived", "V0", 0, "a1"),
        (Minutes(83.0), "task.completed", "T0", 0, "a1"),
    ]
    bookings = world.chargers["C2"].bookings
    assert [(one.booking_id, one.window, one.plan_version) for one in bookings] == [
        ("R1", Window(Minutes(4.0), Minutes(68.0)), 1)
    ]


# --- told of events by hand --------------------------------------------------------------------


def a_world_given_one_straight_task() -> tuple[FleetWorld, Kept]:
    world = FleetWorld(yard((a_task("T0", "N0", "N1"),), vehicles=(V1,)))
    line = Kept()
    assert world.commit(Assign("V1", "T0"), line) is not None
    return world, line


def test_the_run_beginning_and_a_vehicle_waiting_are_told_and_nothing_follows() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    vehicle = world.vehicles["V1"]

    world.advance(telling("run.started", RUN), line)
    world.advance(telling(IDLE, "V1"), line)

    assert vehicle.activity is Activity.IDLE
    assert line.said == []


def test_an_event_no_run_can_say_is_refused() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()

    with pytest.raises(
        SimError, match=r"The world is told of vehicle\.flew, which it puts on the queue of no run"
    ):
        world.advance(telling("vehicle.flew", "V1"), line)
    # What the world says itself is not told to it.
    with pytest.raises(SimError, match=r"told of charge\.cancelled"):
        world.advance(telling("charge.cancelled", "V1"), line)
    assert line.said == []


def test_an_event_about_an_entity_that_is_not_in_the_scenario_is_refused() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling(IDLE, "V9"), line)
    assert (
        str(refused.value)
        == "vehicle V9 breaks activity_transition: there is no such vehicle in scenario YARD"
    )
    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling("task.started", "T9"), line)
    assert (
        str(refused.value)
        == "task T9 breaks status_transition: there is no such task in scenario YARD"
    )


def test_an_event_the_entity_is_not_in_a_state_for_is_refused_and_nothing_is_altered() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    vehicle = world.vehicles["V1"]
    task = world.tasks["T0"]
    world.advance(
        telling(
            "vehicle.departed",
            "V1",
            from_node="N1",
            to_node="N0",
            path=["N1", "N0"],
            purpose="empty",
            depart_min=0.0,
            arrive_min=2.0,
            soc_pct=60.0,
        ),
        line,
    )
    before = world.to_json()

    # V1 is on its way: it cannot set out again, nor arrive as carrying a task.
    told_again: list[tuple[str, dict[str, object], str]] = [
        (
            "vehicle.departed",
            {"purpose": "empty"},
            "it is moving_empty when vehicle.departed happens",
        ),
        (
            "vehicle.departed",
            {"purpose": "loaded"},
            "it is moving_empty when vehicle.departed happens",
        ),
    ]
    for type, payload, said in told_again:
        with pytest.raises(IllegalTransition) as refused:
            world.advance(EventDraft(Minutes(0.0), type, "V1", payload), line)
        assert said in str(refused.value), payload

    assert world.to_json() == before
    assert line.said == []
    assert (vehicle.activity, task.status) == (Activity.MOVING_EMPTY, TaskStatus.ASSIGNED)


def test_taking_up_a_task_is_looked_up_for_the_task_and_its_vehicle_before_anything_moves() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    vehicle = world.vehicles["V1"]
    task = world.tasks["T0"]
    world.advance(telling("vehicle.departed", "V1", purpose="empty"), line)

    # The task may begin; the vehicle may not take it up where it is. Neither is altered.
    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling("task.started", "T0"), line)
    assert str(refused.value) == (
        "vehicle V1 breaks activity_transition: it is moving_empty when task.started happens,"
        " and only a vehicle that is idle can then take up a task"
    )
    assert (task.status, vehicle.activity) == (TaskStatus.ASSIGNED, Activity.MOVING_EMPTY)


def test_an_event_of_a_charge_for_a_plan_without_one_is_refused() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    world.advance(telling("vehicle.departed", "V1", purpose="empty"), line)
    world.advance(telling("vehicle.arrived", "V1", node_id="N0"), line)

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling("charge.queued", "V1"), line)
    assert str(refused.value) == (
        "task T0 breaks activity_transition: its plan has it begin without a charge"
    )
    # And for a vehicle that has been given nothing at all: V0 of the whole fleet.
    bare = FleetWorld(yard((a_task("T0", "N0", "N1"),)))
    bare_line = Kept()
    with pytest.raises(IllegalTransition) as refused:
        bare.advance(telling("charge.started", "V0"), bare_line)
    assert str(refused.value) == (
        "vehicle V0 breaks activity_transition: it is told of charge.started"
        " and has been given nothing"
    )
    with pytest.raises(IllegalTransition) as refused:
        bare.advance(telling("vehicle.arrived", "V0", node_id="N0"), bare_line)
    assert str(refused.value) == (
        "vehicle V0 breaks activity_transition: it is told of vehicle.arrived"
        " and has been given nothing"
    )
    with pytest.raises(IllegalTransition) as refused:
        bare.advance(telling("task.started", "T0"), bare_line)
    assert str(refused.value) == (
        "task T0 breaks status_transition: it is pending when task.started happens,"
        " and only a task that is assigned can then begin"
    )
    assert bare_line.said == []


def test_an_event_of_a_task_that_has_been_given_to_no_vehicle_is_refused() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    world.tasks["T0"].vehicle_id = None
    world.advance(telling("vehicle.departed", "V1", purpose="empty"), line)
    world.advance(telling("vehicle.arrived", "V1", node_id="N0"), line)

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling("task.started", "T0"), line)
    assert str(refused.value) == "task T0 breaks status_transition: it has been given to no vehicle"


def test_a_vehicle_told_it_is_unplugged_before_it_was_plugged_in_is_refused() -> None:
    world = FleetWorld(yard((a_task("T0", "N2", "N0"),)))
    line = Kept()
    assert world.commit(Assign("V0", "T0", "C2"), line) is not None
    world.advance(telling("vehicle.departed", "V0", purpose="to_charger"), line)
    before = world.to_json()

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling(CHARGE_ENDED, "V0"), line)
    assert str(refused.value) == (
        "vehicle V0 breaks activity_transition: it is moving_empty when charge.ended happens,"
        " and only a vehicle that is charging can then be unplugged"
    )
    assert world.to_json() == before


def test_a_charger_that_keeps_nothing_for_a_charge_under_way_cannot_be_unplugged_from() -> None:
    """A vehicle charging, with the charger's booking for it gone: a saved world gone wrong.

    Nothing is altered, and the charger is not freed for the next vehicle.
    """
    world = FleetWorld(yard((a_task("T0", "N2", "N0"),)))
    line = Kept()
    assert world.commit(Assign("V0", "T0", "C2"), line) is not None
    world.advance(telling("vehicle.departed", "V0", purpose="to_charger"), line)
    world.advance(telling("vehicle.arrived", "V0", node_id="N2"), line)
    world.advance(telling("charge.queued", "V0"), line)
    world.advance(telling("charge.started", "V0"), line)
    vehicle = world.vehicles["V0"]
    charger = world.chargers["C2"]
    assert (vehicle.activity, charger.status) == (Activity.CHARGING, ChargerStatus.OCCUPIED)
    charger.bookings[0].status = BookingStatus.CANCELLED
    line.said.clear()
    before = world.to_json()

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling(CHARGE_ENDED, "V0"), line)

    assert (
        str(refused.value)
        == "charger C2 breaks reservation: it keeps nothing for task T0 of vehicle V0"
    )
    assert world.to_json() == before
    assert line.said == []


def test_a_charger_taken_already_cannot_be_plugged_into_and_the_vehicle_stays_as_it_is() -> None:
    world = FleetWorld(yard((a_task("T0", "N2", "N0"),)))
    line = Kept()
    assert world.commit(Assign("V0", "T0", "C2"), line) is not None
    world.advance(telling("vehicle.departed", "V0", purpose="to_charger"), line)
    world.advance(telling("vehicle.arrived", "V0", node_id="N2"), line)
    world.advance(telling("charge.queued", "V0"), line)
    vehicle = world.vehicles["V0"]
    charger = world.chargers["C2"]
    assert (vehicle.activity, line.said_types()) == (
        Activity.QUEUED,
        ["task.assigned", "soc.critical"],
    )
    charger.status = ChargerStatus.OCCUPIED
    before = world.to_json()

    with pytest.raises(IllegalTransition) as refused:
        world.advance(telling("charge.started", "V0"), line)
    assert str(refused.value) == (
        "charger C2 breaks status_transition: it is occupied when charge.started happens,"
        " and only a charger that is available can then be plugged into"
    )
    assert vehicle.activity is Activity.QUEUED
    assert world.to_json() == before
    assert line.said_types() == ["task.assigned", "soc.critical"]


def test_a_vehicle_arriving_is_said_to_be_critical_or_low_and_idle_as_what_it_comes_to() -> None:
    world, line = a_world_given_one_straight_task()
    line.said.clear()
    vehicle = world.vehicles["V1"]

    world.advance(telling("vehicle.departed", "V1", purpose="empty"), line)
    world.advance(telling("vehicle.arrived", "V1", node_id="N0"), line)
    assert (vehicle.activity, vehicle.stands) == (Activity.IDLE, Standing("N0", 58.0, Minutes(0.0)))
    # 58 is over its threshold, and it has its task: nothing is said of it.
    assert line.said_types() == []

    world.advance(telling("task.started", "T0"), line)
    assert (vehicle.activity, world.tasks["T0"].status) == (Activity.HANDLING, TaskStatus.STARTED)
    world.advance(telling("vehicle.departed", "V1", purpose="loaded"), line)
    assert vehicle.activity is Activity.MOVING_LOADED
    world.advance(telling("vehicle.arrived", "V1", node_id="N1"), line)
    world.advance(telling("task.completed", "T0"), line)

    assert (vehicle.activity, vehicle.stands, vehicle.work) == (
        Activity.IDLE,
        Standing("N1", 55.0, Minutes(0.0)),
        [],
    )
    assert line.said_types() == ["vehicle.idle"]
    assert close(
        line.said[-1].payload,
        {"vehicle_id": "V1", "node_id": "N1", "since_min": 0.0, "soc_pct": 55.0},
    )


# --- the end of the shift ---------------------------------------------------------------------


def test_a_task_under_way_when_the_shift_ends_is_done_on_paper_after_the_shift() -> None:
    # V1 with 60 at N0 carries one container the length of the yard: it would arrive at 17.5.
    engine = load(
        yard(
            (a_task("T0", "N0", "N3"),),
            vehicles=(a_vehicle("V1", "N0", 60.0),),
            shift_length_min=Minutes(15.0),
        ),
        Scripted({1: [Assign("V1", "T0")]}),
    )
    world = engine.world
    assert isinstance(world, FleetWorld)

    events = played_out(engine)

    assert stream(events) == [
        *ONE_STARTING,
        (0.0, "task.released", "T0"),
        (0.0, "task.assigned", "T0"),
        (0.0, "task.started", "T0"),
        (10.0, "vehicle.departed", "V1"),
        (15.0, "task.completed", "T0"),
        (15.0, "run.finished", RUN),
    ]
    assert the(events, "task.completed", "T0").payload["finish_min"] == 17.5
    assert world.tasks["T0"].status is TaskStatus.COMPLETED_AFTER_SHIFT
    vehicle = world.vehicles["V1"]
    # Done on paper: nothing of it is left for the vehicle to do; it was carrying at 15.
    assert (vehicle.work, vehicle.activity) == ([], Activity.MOVING_LOADED)


def test_a_task_done_at_the_last_minute_of_the_shift_is_done_in_the_shift() -> None:
    engine = load(
        yard(
            (a_task("T0", "N0", "N3"),),
            vehicles=(a_vehicle("V1", "N0", 60.0),),
            shift_length_min=Minutes(17.5),
        ),
        Scripted({1: [Assign("V1", "T0")]}),
    )
    world = engine.world
    assert isinstance(world, FleetWorld)

    events = played_out(engine)

    assert stream(events)[-4:] == [
        (17.5, "vehicle.arrived", "V1"),
        (17.5, "task.completed", "T0"),
        (17.5, "vehicle.idle", "V1"),
        (17.5, "run.finished", RUN),
    ]
    assert world.tasks["T0"].status is TaskStatus.COMPLETED


def test_a_charge_under_way_when_the_shift_ends_ends_with_it() -> None:
    # The chargers are there for longer than the shift, so that a charge can
    # be under way at its end.
    engine = charged_task(shift=30.0, chargers_until=480.0)
    world = engine.world
    assert isinstance(world, FleetWorld)

    events = played_out(engine)

    ended = the(events, "charge.ended", "V0")
    assert ended.t == Minutes(30.0)
    assert close(
        ended.payload,
        {
            "vehicle_id": "V0",
            "charger_id": "C2",
            "start_min": 4.0,
            "end_min": 30.0,
            "energy_kwh": 26.0,
            "soc_before_pct": 16.0,
            "soc_after_pct": 42.0,
            "wait_min": 0.0,
            "reason": "shift_end",
        },
    )
    assert stream(events)[-2:] == [(30.0, "charge.ended", "V0"), (30.0, "run.finished", RUN)]
    vehicle = world.vehicles["V0"]
    assert vehicle.activity is Activity.IDLE
    assert vehicle.stands == Standing("N2", 42.0, Minutes(30.0))
    # The task was never begun: it is neither done nor released.
    assert (len(vehicle.work), world.tasks["T0"].status) == (1, TaskStatus.ASSIGNED)


def test_a_run_ended_before_the_shift_is_over_leaves_everything_as_it_stands() -> None:
    engine = charged_task(shift=30.0, chargers_until=480.0)
    world = engine.world
    assert isinstance(world, FleetWorld)
    vehicle = world.vehicles["V0"]

    engine.step_to()
    engine.step_to(Minutes(10.0), stop_at_decision_point=False)
    assert vehicle.activity is Activity.CHARGING
    said = engine.abort("cancelled")

    assert [one.type for one in said] == ["run.finished"]
    assert vehicle.activity is Activity.CHARGING
    assert len(vehicle.work) == 1
    assert (world.tasks["T0"].status, world.chargers["C2"].status) == (
        TaskStatus.ASSIGNED,
        ChargerStatus.OCCUPIED,
    )
