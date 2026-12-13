"""What the world does when a charger goes out of service.

Every chain of events below is worked out by hand from the numbers of the yard
(``tests.support.yard``); the task of the first tests starts at the charger C2,
where V0 arrives with 16 kilowatt hours at minute 4 and is charged to 80 by 68.

An outage is let into the run as soon as it is announced. From then on no
charge is planned in its stretch. When its minute comes the charger goes out,
a charge under way is cut off with what it has delivered, a charge promised
and not begun is cancelled, and the tasks these charges were for, with every
task planned after them, are given back to the policy. A vehicle that has set
out for the charger is left to arrive.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from portev.domain import Minutes, Window
from portev.sim import (
    Activity,
    Assign,
    Assignment,
    BookingStatus,
    ChargerStatus,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    Event,
    EventDraft,
    FleetWorld,
    Moment,
    SimEngine,
    Standing,
    TaskStatus,
)
from portev.sim.errors import SimError
from tests.support.fleet_run import Kept, Scripted, load, played_out, stream
from tests.support.toy_run import RUN, to_the_end
from tests.support.yard import a_task, a_vehicle, yard

V0 = a_vehicle("V0", "N0", 20.0)
V1 = a_vehicle("V1", "N1", 60.0)
V3 = a_vehicle("V3", "N2", 16.0)

THE_START = [
    (0.0, "run.started", RUN),
    (0.0, "vehicle.idle", "V0"),
    (0.0, "vehicle.idle", "V1"),
    (0.0, "vehicle.idle", "V2"),
    (0.0, "task.released", "T0"),
    (0.0, "task.assigned", "T0"),
]
THE_END = [(480.0, "run.finished", RUN)]


def telling(type: str, entity: str) -> EventDraft:
    """An event as a test tells it to the world by hand."""
    return EventDraft(Minutes(0.0), type, entity, {})


def an_outage(event_id: str, charger_id: str, start: float, duration: float = 10.0) -> Disturbance:
    """A charger out of service from `start` for `duration` minutes."""
    return Disturbance(
        event_id,
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(start),
        Minutes(duration),
        charger_id,
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


def the(events: Sequence[Event], type: str, entity: str, at: float | None = None) -> Event:
    found = [
        one
        for one in events
        if one.type == type and one.entity == entity and (at is None or one.t == Minutes(at))
    ]
    assert len(found) == 1, [(one.t, one.type, one.entity) for one in found]
    return found[0]


def charged_task(policy: Scripted | None = None) -> SimEngine:
    """The yard with one task from N2 for V0.

    Given at the first decision point, by way of the charger C2.
    """
    return load(
        yard((a_task("T0", "N2", "N0"),)), policy or Scripted({1: [Assign("V0", "T0", "C2")]})
    )


def world_of(engine: SimEngine) -> FleetWorld:
    world = engine.world
    assert isinstance(world, FleetWorld)
    return world


# --- what is let in --------------------------------------------------------


def test_nothing_but_a_charger_outage_is_let_in_and_nothing_is_said_of_what_is_not() -> None:
    engine = charged_task()
    engine.step_to()
    world = world_of(engine)
    before = world.to_json()
    surge = Disturbance(
        "D9",
        DisturbanceType.TRAVEL_TIME_SURGE,
        Minutes(10.0),
        Minutes(5.0),
        "C2",
        1.5,
        DisturbanceUnit.TRAVEL_TIME_MULTIPLIER,
    )

    for refused, said in (
        (
            surge,
            "A travel_time_surge cannot be let into this world: it lets in a charger outage only",
        ),
        (
            an_outage("D1", "C9", 10.0),
            "disturbance D1 is out for C9, and no charger of scenario YARD is called so",
        ),
        (
            an_outage("D1", "C2", 10.0, 0.0),
            "disturbance D1 lasts no time, and nothing is out of service for no time",
        ),
    ):
        with pytest.raises(SimError) as error:
            engine.inject(refused)
        assert said in str(error.value)
    assert world.to_json() == before
    assert world.let_in == {}


def test_an_outage_that_takes_effect_in_the_past_or_is_let_in_twice_is_refused() -> None:
    engine = charged_task()
    engine.step_to()
    engine.step_to(Minutes(10.0), stop_at_decision_point=False)
    world = world_of(engine)
    before = world.to_json()

    with pytest.raises(SimError) as error:
        engine.inject(an_outage("D1", "C2", 5.0))
    assert str(error.value) == "disturbance D1 takes effect at 5.0, and the run is at 10.0"
    assert world.to_json() == before
    assert engine.inject(an_outage("D1", "C2", 10.0))[0].type == "disturbance.injected"
    let_in = world.to_json()
    with pytest.raises(SimError) as error:
        engine.inject(an_outage("D1", "C0", 20.0))
    assert str(error.value) == "disturbance D1 is let into the run already"
    assert world.to_json() == let_in
    assert list(world.let_in) == ["D1"]
    assert world.let_in["D1"].target_id == "C2"


def test_what_is_said_when_an_outage_is_let_in_and_what_the_world_keeps_of_it() -> None:
    engine = charged_task()
    engine.step_to()
    world = world_of(engine)

    said = engine.inject(an_outage("D1", "C2", 30.0))

    assert len(said) == 1
    assert said[0].t == Minutes(0.0)
    assert said[0].payload == {
        "disturbance_id": "D1",
        "event_type": "charger_outage",
        "target_id": "C2",
        "magnitude": 1.0,
        "unit": "charger_count",
        "apply_at_min": 30.0,
    }
    charger = world.chargers["C2"]
    assert list(world.let_in) == ["D1"]
    # Kept from the moment it is announced, so that nothing is planned in its stretch.
    assert charger.outages == {"D1": Window(Minutes(30.0), Minutes(40.0))}
    assert charger.is_out(Minutes(35.0))
    assert charger.status is ChargerStatus.AVAILABLE


def test_told_of_an_outage_that_was_never_let_in_the_world_refuses() -> None:
    world = FleetWorld(yard(()))
    line = Kept()

    for type in ("disturbance.applied", "disturbance.expired"):
        with pytest.raises(SimError) as error:
            world.advance(telling(type, "D9"), line)
        assert str(error.value) == f"{type} is told of D9, which was not let into the run"
    assert line.said == []


# --- what is planned around an announced outage ----------------------------


def test_no_charge_is_planned_in_the_stretch_of_an_outage_announced() -> None:
    engine = charged_task(Scripted({}))
    world = world_of(engine)
    engine.step_to()

    before = world.preview(Assign("V0", "T0", "C2"))
    engine.inject(an_outage("D1", "C2", 30.0))
    after = world.preview(Assign("V0", "T0", "C2"))

    assert isinstance(before, Assignment) and isinstance(after, Assignment)
    assert before.charge is not None and after.charge is not None
    assert (before.charge.start_min, before.charge.end_min) == (Minutes(4.0), Minutes(68.0))
    # It still sets out at once and waits at the charger from 30 to 40.
    assert (after.charge.arrive_min, after.charge.wait_min) == (Minutes(4.0), Minutes(36.0))
    assert (after.charge.start_min, after.charge.end_min) == (Minutes(40.0), Minutes(104.0))
    assert after.finish_min == Minutes(119.0)


def test_a_policy_is_shown_an_outage_in_effect_and_one_announced() -> None:
    engine = load(yard((a_task("T0", "N2", "N0"),)), Scripted({}))
    world = world_of(engine)
    engine.step_to()
    engine.inject(an_outage("D1", "C2", 30.0))

    engine.step_to(Minutes(20.0), stop_at_decision_point=False)
    announced = world.observe(Moment(Minutes(20.0), 1, "task.released"))
    engine.step_to(Minutes(35.0), stop_at_decision_point=False)
    in_effect = world.observe(Moment(Minutes(35.0), 2, "disturbance.applied"))
    engine.step_to(Minutes(45.0), stop_at_decision_point=False)
    over = world.observe(Moment(Minutes(45.0), 3, "disturbance.expired"))

    window = Window(Minutes(30.0), Minutes(40.0))
    assert announced.disturbances == ()
    assert announced.chargers["C2"].outages == (window,)
    assert announced.chargers["C2"].status is ChargerStatus.AVAILABLE
    assert [one.event_id for one in in_effect.disturbances] == ["D1"]
    assert in_effect.chargers["C2"].status is ChargerStatus.OUT_OF_SERVICE
    assert over.disturbances == ()
    assert over.chargers["C2"].outages == ()
    assert over.chargers["C2"].status is ChargerStatus.AVAILABLE


# --- a charge under way is cut off -----------------------------------------


def test_a_charge_under_way_is_cut_off_with_what_it_has_delivered() -> None:
    engine = charged_task()

    events = played_out(engine, an_outage("D1", "C2", 30.0))

    assert stream(events) == [
        *THE_START,
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V0"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "charge.queued", "V0"),
        (4.0, "charge.started", "V0"),
        (30.0, "disturbance.applied", "D1"),
        (30.0, "charger.outage", "C2"),
        (30.0, "charge.ended", "V0"),
        (30.0, "task.released", "T0"),
        (30.0, "vehicle.idle", "V0"),
        (40.0, "disturbance.expired", "D1"),
        (40.0, "charger.restored", "C2"),
        *THE_END,
    ]


def test_what_is_said_of_a_charge_cut_off_by_an_outage() -> None:
    engine = charged_task()

    events = played_out(engine, an_outage("D1", "C2", 30.0))

    applied = the(events, "disturbance.applied", "D1")
    assert applied.t == Minutes(30.0)
    assert applied.payload == {
        "disturbance_id": "D1",
        "event_type": "charger_outage",
        "target_id": "C2",
        "magnitude": 1.0,
        "unit": "charger_count",
        "start_min": 30.0,
        "duration_min": 10.0,
    }
    outage = the(events, "charger.outage", "C2")
    assert outage.t == Minutes(30.0)
    assert outage.payload == {"until_min": 40.0}
    ended = the(events, "charge.ended", "V0")
    # 26 minutes at a kilowatt hour a minute: 16 and 26 make 42.
    assert ended.t == Minutes(30.0)
    assert ended.payload == pytest.approx(
        {
            "vehicle_id": "V0",
            "charger_id": "C2",
            "start_min": 4.0,
            "end_min": 30.0,
            "energy_kwh": 26.0,
            "soc_before_pct": 16.0,
            "soc_after_pct": 42.0,
            "wait_min": 0.0,
            "reason": "charger_outage",
        }
    )
    released = the(events, "task.released", "T0", at=30.0)
    assert released.payload["vehicle_id"] == "V0"
    expired = the(events, "disturbance.expired", "D1")
    assert expired.t == Minutes(40.0)
    assert expired.payload["end_min"] == 40.0
    assert the(events, "charger.restored", "C2").payload == {"restored_min": 40.0}


def test_what_the_world_keeps_after_a_charge_was_cut_off() -> None:
    engine = charged_task()
    world = world_of(engine)

    played_out(engine, an_outage("D1", "C2", 30.0))

    vehicle = world.vehicles["V0"]
    assert vehicle.activity is Activity.IDLE
    assert vehicle.stands == Standing("N2", 42.0, Minutes(30.0))
    assert (vehicle.work, vehicle.charger_id, vehicle.on_the_way) == ([], None, None)
    assert world.tasks["T0"].status is TaskStatus.RELEASED
    assert (world.tasks["T0"].vehicle_id, world.tasks["T0"].planned_start_min) == (None, None)
    charger = world.chargers["C2"]
    assert charger.status is ChargerStatus.AVAILABLE
    assert charger.outages == {}
    # Plugged in for it, whatever the charge came to.
    assert [(one.status) for one in charger.bookings] == [BookingStatus.COMPLETED]
    assert world.let_in == {}


def test_an_outage_beginning_as_the_charge_begins_cuts_it_off_with_nothing_delivered() -> None:
    engine = charged_task()
    engine.step_to()
    engine.step_to(Minutes(4.0), stop_at_decision_point=False)
    assert world_of(engine).vehicles["V0"].activity is Activity.CHARGING
    said = engine.inject(an_outage("D1", "C2", 4.0, 2.0))

    events = list(said) + list(to_the_end(engine).events)

    ended = the(events, "charge.ended", "V0")
    assert (ended.t, ended.payload["energy_kwh"], ended.payload["soc_after_pct"]) == (
        Minutes(4.0),
        0.0,
        pytest.approx(16.0),
    )
    assert ended.payload["reason"] == "charger_outage"
    assert stream(events)[:6] == [
        (4.0, "disturbance.injected", "D1"),
        (4.0, "disturbance.applied", "D1"),
        (4.0, "charger.outage", "C2"),
        (4.0, "charge.ended", "V0"),
        (4.0, "task.released", "T0"),
        (4.0, "vehicle.idle", "V0"),
    ]


def test_a_charge_promised_and_not_begun_is_cancelled_with_all_that_was_planned_after_it() -> None:
    """V0 charges from 4 to 68; V3 waits from 0 for the same charger, for 68 to 132.

    The charger is out from 60 to 70. V0 is cut off at 60. The charge V3 waited
    for is cancelled: V3 waits no longer, and both its tasks are given back.
    """
    engine = load(
        yard(
            (a_task("T0", "N2", "N0"), a_task("T1", "N2", "N1"), a_task("T2", "N1", "N0")),
            vehicles=(V0, V3),
            chargers=(("C2", "N2"),),
        ),
        Scripted(
            {
                1: [
                    Assign("V0", "T0", "C2"),
                    Assign("V3", "T1", "C2"),
                    Assign("V3", "T2"),
                ]
            }
        ),
    )
    world = world_of(engine)

    events = played_out(engine, an_outage("D1", "C2", 60.0))

    assert stream(events) == [
        (0.0, "run.started", RUN),
        (0.0, "vehicle.idle", "V0"),
        (0.0, "vehicle.idle", "V3"),
        (0.0, "task.released", "T0"),
        (0.0, "task.released", "T1"),
        (0.0, "task.released", "T2"),
        (0.0, "task.assigned", "T0"),
        (0.0, "task.assigned", "T1"),
        (0.0, "task.assigned", "T2"),
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V0"),
        (0.0, "charge.queued", "V3"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "charge.queued", "V0"),
        (4.0, "charge.started", "V0"),
        (60.0, "disturbance.applied", "D1"),
        (60.0, "charger.outage", "C2"),
        (60.0, "charge.ended", "V0"),
        (60.0, "task.released", "T0"),
        (60.0, "vehicle.idle", "V0"),
        (60.0, "charge.cancelled", "V3"),
        (60.0, "task.released", "T1"),
        (60.0, "task.released", "T2"),
        (60.0, "vehicle.idle", "V3"),
        (70.0, "disturbance.expired", "D1"),
        (70.0, "charger.restored", "C2"),
        *THE_END,
    ]
    cancelled = the(events, "charge.cancelled", "V3")
    assert cancelled.payload == {
        "vehicle_id": "V3",
        "charger_id": "C2",
        "cancelled_at_min": 60.0,
        "reservation_start_min": 68.0,
        "reason": "charger_outage",
    }
    ended = the(events, "charge.ended", "V0")
    assert (ended.payload["energy_kwh"], ended.payload["soc_after_pct"]) == (56.0, 72.0)
    v3 = world.vehicles["V3"]
    # It stood at the charger from the start; it is idle from the minute it stops waiting.
    assert (v3.activity, v3.stands, v3.work) == (
        Activity.IDLE,
        Standing("N2", 16.0, Minutes(0.0)),
        [],
    )
    idle = the(events, "vehicle.idle", "V3", at=60.0)
    assert idle.payload == pytest.approx(
        {"vehicle_id": "V3", "node_id": "N2", "since_min": 60.0, "soc_pct": 16.0}
    )
    assert [world.tasks[one].status for one in ("T0", "T1", "T2")] == [TaskStatus.RELEASED] * 3
    assert [(one.booking_id, one.status) for one in world.chargers["C2"].bookings] == [
        ("R1", BookingStatus.COMPLETED),
        ("R2", BookingStatus.CANCELLED),
    ]


def test_a_charge_cut_off_takes_with_it_the_later_charges_of_the_vehicle() -> None:
    """V1 charges at C2 from 2 to 24 for T1, does T1, is to charge at C0 from 39 for T2, then T3.

    C2 is out from 10 to 20: the charge under way is cut, and with T1 the
    charge promised at C0 for T2 is dropped, and T2 and T3 given back.
    """
    engine = load(
        yard(
            (a_task("T1", "N2", "N0"), a_task("T2", "N0", "N3"), a_task("T3", "N3", "N0")),
            vehicles=(V1,),
        ),
        Scripted({1: [Assign("V1", "T1", "C2"), Assign("V1", "T2", "C0"), Assign("V1", "T3")]}),
    )
    world = world_of(engine)

    events = played_out(engine, an_outage("D1", "C2", 10.0))

    assert stream(events) == [
        (0.0, "run.started", RUN),
        (0.0, "vehicle.idle", "V1"),
        (0.0, "task.released", "T1"),
        (0.0, "task.released", "T2"),
        (0.0, "task.released", "T3"),
        (0.0, "task.assigned", "T1"),
        (0.0, "task.assigned", "T2"),
        (0.0, "task.assigned", "T3"),
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V1"),
        (2.0, "vehicle.arrived", "V1"),
        (2.0, "charge.queued", "V1"),
        (2.0, "charge.started", "V1"),
        (10.0, "disturbance.applied", "D1"),
        (10.0, "charger.outage", "C2"),
        (10.0, "charge.ended", "V1"),
        (10.0, "task.released", "T1"),
        (10.0, "charge.cancelled", "V1"),
        (10.0, "task.released", "T2"),
        (10.0, "task.released", "T3"),
        (10.0, "vehicle.idle", "V1"),
        (20.0, "disturbance.expired", "D1"),
        (20.0, "charger.restored", "C2"),
        *THE_END,
    ]
    ended = the(events, "charge.ended", "V1")
    assert (ended.payload["energy_kwh"], ended.payload["soc_after_pct"]) == (
        8.0,
        pytest.approx(66.0),
    )
    cancelled = the(events, "charge.cancelled", "V1")
    assert cancelled.payload == {
        "vehicle_id": "V1",
        "charger_id": "C0",
        "cancelled_at_min": 10.0,
        "reservation_start_min": 39.0,
        "reason": "plan_superseded",
    }
    v1 = world.vehicles["V1"]
    assert v1.activity is Activity.IDLE
    assert v1.stands.soc_kwh == pytest.approx(66.0)
    assert [
        (one.charger_id, [b.status for b in one.bookings]) for one in world.chargers.values()
    ] == [
        ("C0", [BookingStatus.CANCELLED]),
        ("C2", [BookingStatus.COMPLETED]),
    ]


# --- a vehicle that has set out is left to arrive --------------------------


def test_a_vehicle_that_has_set_out_for_the_charger_is_left_to_arrive() -> None:
    engine = charged_task()

    events = played_out(engine, an_outage("D1", "C2", 2.0, 8.0))

    assert stream(events) == [
        *THE_START,
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V0"),
        (2.0, "disturbance.applied", "D1"),
        (2.0, "charger.outage", "C2"),
        (2.0, "charge.cancelled", "V0"),
        (2.0, "task.released", "T0"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "vehicle.idle", "V0"),
        (10.0, "disturbance.expired", "D1"),
        (10.0, "charger.restored", "C2"),
        *THE_END,
    ]
    cancelled = the(events, "charge.cancelled", "V0")
    assert cancelled.payload == {
        "vehicle_id": "V0",
        "charger_id": "C2",
        "cancelled_at_min": 2.0,
        "reservation_start_min": 4.0,
        "reason": "charger_outage",
    }


def test_while_it_is_left_to_arrive_the_vehicle_is_on_its_way_and_free_where_it_arrives() -> None:
    engine = charged_task()
    world = world_of(engine)
    engine.step_to()
    engine.inject(an_outage("D1", "C2", 2.0, 8.0))
    vehicle = world.vehicles["V0"]

    engine.step_to(Minutes(3.0), stop_at_decision_point=False)

    assert vehicle.activity is Activity.MOVING_EMPTY
    assert vehicle.work == []
    assert (vehicle.task_id, vehicle.charger_id) == (None, None)
    on_the_way = vehicle.on_the_way
    assert on_the_way is not None
    assert (on_the_way.from_node, on_the_way.to_node, on_the_way.arrive_min) == (
        "N0",
        "N2",
        Minutes(4.0),
    )
    assert on_the_way.arrives_with_kwh == 16.0
    assert vehicle.when_free == Standing("N2", 16.0, Minutes(4.0))
    seen = world.observe(Moment(Minutes(3.0), 2, "disturbance.applied"))
    assert seen.vehicles["V0"].activity is Activity.MOVING_EMPTY
    assert seen.vehicles["V0"].free_from_min == Minutes(4.0)
    assert seen.vehicles["V0"].when_free.node_id == "N2"


def test_a_vehicle_left_to_arrive_can_be_charged_after_the_outage() -> None:
    engine = charged_task(Scripted({1: [Assign("V0", "T0", "C2")], 2: [Assign("V0", "T0", "C2")]}))
    world = world_of(engine)
    engine.step_to()
    events = list(engine.inject(an_outage("D1", "C2", 2.0, 8.0)))

    events += list(to_the_end(engine).events)

    assert stream(events)[:16] == [
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V0"),
        (2.0, "disturbance.applied", "D1"),
        (2.0, "charger.outage", "C2"),
        (2.0, "charge.cancelled", "V0"),
        (2.0, "task.released", "T0"),
        # Asked again as the outage takes effect, the policy gives the task back: from where the
        # vehicle will arrive, with what it will arrive with, after the stretch of the outage.
        (2.0, "task.assigned", "T0"),
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "charge.queued", "V0"),
        (10.0, "disturbance.expired", "D1"),
        (10.0, "charger.restored", "C2"),
        (10.0, "charge.started", "V0"),
        (74.0, "charge.ended", "V0"),
        (74.0, "task.started", "T0"),
        (84.0, "vehicle.departed", "V0"),
    ]
    assert stream(events)[16:] == [
        (89.0, "vehicle.arrived", "V0"),
        (89.0, "task.completed", "T0"),
        (89.0, "vehicle.idle", "V0"),
        *THE_END,
    ]
    started = the(events, "charge.started", "V0")
    assert (started.payload["start_min"], started.payload["wait_min"]) == (10.0, 6.0)
    assert world.vehicles["V0"].on_the_way is None
    assert world.vehicles["V0"].stands == Standing("N0", 75.0, Minutes(89.0))
    assert world.tasks["T0"].status is TaskStatus.COMPLETED


def test_a_vehicle_on_its_way_from_an_earlier_take_back_keeps_to_that_way() -> None:
    """The task is given back while the vehicle drives, and given again at once.

    A second outage then lies over the new charge. The vehicle is not on its
    way to that one: all of it is taken back, and the way the vehicle is on,
    from the first charge, is what it is left to arrive by.
    """
    engine = charged_task(Scripted({1: [Assign("V0", "T0", "C2")], 2: [Assign("V0", "T0", "C2")]}))
    engine.step_to()
    events = list(engine.inject(an_outage("D1", "C2", 2.0, 8.0)))
    step = engine.step_to()
    events += list(step.events)
    events += list(engine.inject(an_outage("D2", "C2", 3.0, 9.0)))

    events += list(to_the_end(engine).events)

    assert stream(events)[:12] == [
        (0.0, "disturbance.injected", "D1"),
        (0.0, "vehicle.departed", "V0"),
        (2.0, "disturbance.applied", "D1"),
        (2.0, "charger.outage", "C2"),
        (2.0, "charge.cancelled", "V0"),
        (2.0, "task.released", "T0"),
        (2.0, "task.assigned", "T0"),
        (2.0, "disturbance.injected", "D2"),
        (3.0, "disturbance.applied", "D2"),
        # Told of the later outage, the charger is out until the later of the two ends.
        (3.0, "charger.outage", "C2"),
        (3.0, "charge.cancelled", "V0"),
        (3.0, "task.released", "T0"),
    ]
    cancelled = [one for one in events if one.type == "charge.cancelled"]
    assert len(cancelled) == 2
    assert cancelled[1].payload == {
        "vehicle_id": "V0",
        "charger_id": "C2",
        "cancelled_at_min": 3.0,
        "reservation_start_min": 10.0,
        "reason": "charger_outage",
    }
    outage = [one for one in events if one.type == "charger.outage"]
    assert [one.payload["until_min"] for one in outage] == [10.0, 12.0]
    assert stream(events)[12:18] == [
        # Arrived by the way it was on from the start: at N2, with 16, at 4.
        (4.0, "vehicle.arrived", "V0"),
        (4.0, "soc.critical", "V0"),
        (4.0, "vehicle.idle", "V0"),
        (10.0, "disturbance.expired", "D1"),
        (12.0, "disturbance.expired", "D2"),
        (12.0, "charger.restored", "C2"),
    ]
    world = world_of(engine)
    vehicle = world.vehicles["V0"]
    assert vehicle.stands == Standing("N2", 16.0, Minutes(4.0))
    assert (vehicle.work, vehicle.on_the_way) == ([], None)
    assert world.tasks["T0"].status is TaskStatus.RELEASED


# --- outages on top of each other ------------------------------------------


def test_outages_on_top_of_each_other_keep_a_charger_out_until_the_last_ends() -> None:
    """Two outages of the same stretch on C0, and two that overlap on C2.

    A charger is told out of service as each begins, until the last of them
    ends, and told back in service once, when the last of them is over.
    """
    engine = load(yard(()), Scripted({}))

    events = list(engine.step_to(Minutes(0.0)).events)
    for outage in (
        an_outage("D1", "C0", 30.0),
        an_outage("D2", "C0", 30.0),
        an_outage("D3", "C2", 35.0, 15.0),
        an_outage("D4", "C2", 20.0, 20.0),
    ):
        events += engine.inject(outage)
    events += list(to_the_end(engine).events)

    assert stream(events) == [
        *THE_START[:4],
        (0.0, "disturbance.injected", "D1"),
        (0.0, "disturbance.injected", "D2"),
        (0.0, "disturbance.injected", "D3"),
        (0.0, "disturbance.injected", "D4"),
        (20.0, "disturbance.applied", "D4"),
        (20.0, "charger.outage", "C2"),
        (30.0, "disturbance.applied", "D1"),
        (30.0, "charger.outage", "C0"),
        (30.0, "disturbance.applied", "D2"),
        (30.0, "charger.outage", "C0"),
        (35.0, "disturbance.applied", "D3"),
        (35.0, "charger.outage", "C2"),
        # D1 and D2 end at the same minute: C0 is told back in service once.
        # D4 ends with D3 still keeping C2 out: C2 is not told back yet.
        (40.0, "disturbance.expired", "D1"),
        (40.0, "charger.restored", "C0"),
        (40.0, "disturbance.expired", "D2"),
        (40.0, "disturbance.expired", "D4"),
        (50.0, "disturbance.expired", "D3"),
        (50.0, "charger.restored", "C2"),
        *THE_END,
    ]
    told = [one.payload["until_min"] for one in events if one.type == "charger.outage"]
    assert told == [50.0, 40.0, 40.0, 50.0]
    world = world_of(engine)
    assert [one.status for one in world.chargers.values()] == [
        ChargerStatus.AVAILABLE,
        ChargerStatus.AVAILABLE,
    ]
    assert world.let_in == {}


def test_an_outage_beginning_at_the_minute_a_charge_ends_leaves_the_charge_be() -> None:
    # V0 is unplugged at 68, the minute the charger goes out:
    # the charge is over before the outage begins.
    engine = charged_task()

    events = played_out(engine, an_outage("D1", "C2", 68.0))

    assert stream(events)[12:] == [
        (68.0, "charge.ended", "V0"),
        (68.0, "task.started", "T0"),
        (68.0, "disturbance.applied", "D1"),
        (68.0, "charger.outage", "C2"),
        (78.0, "vehicle.departed", "V0"),
        (78.0, "disturbance.expired", "D1"),
        (78.0, "charger.restored", "C2"),
        (83.0, "vehicle.arrived", "V0"),
        (83.0, "task.completed", "T0"),
        (83.0, "vehicle.idle", "V0"),
        *THE_END,
    ]


def test_an_outage_that_lies_wholly_before_a_promised_charge_leaves_it_be() -> None:
    # V3 waits from 0 for its charge from 68: an outage from 60 to 70 cancels it (above); one
    # from 30 to 40 is over before it begins.
    engine = load(
        yard(
            (a_task("T0", "N2", "N0"), a_task("T1", "N2", "N1")),
            vehicles=(V0, V3),
            chargers=(("C2", "N2"),),
        ),
        Scripted({1: [Assign("V0", "T0", "C2"), Assign("V3", "T1", "C2")]}),
    )

    events = played_out(engine, an_outage("D1", "C2", 30.0))

    assert [one.entity for one in events if one.type == "charge.cancelled"] == []
    started = [one for one in events if one.type == "charge.started"]
    assert [(one.t, one.entity) for one in started] == [(Minutes(4.0), "V0"), (Minutes(68.0), "V3")]
