"""The world saved as JSON and read back, with no trust.

What the world keeps is saved with the run (``test_engine_state`` has the run).
A saved world is read back field by field, every value looked at before it is
used: a field that is not there, or a value that is not what the kernel wrote,
is said by a ``BrokenState`` that names the place, and the world is left as it
was. What is read back is the world as it was saved, and a run taken up from
it goes on as it would have.

The runs here are stopped where the world keeps something of every kind there
is to keep: bookings completed, cancelled and still kept on a charger that is
out of service, tasks in three statuses, a vehicle with work queued behind
the work it is at, a vehicle left to arrive, one charging and one waiting for
the charger.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from portev.domain import Minutes
from portev.sim import (
    Activity,
    Assign,
    ChargerStatus,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FleetWorld,
    SimEngine,
    SimScenario,
    TaskStatus,
)
from portev.sim.errors import BrokenState
from tests.support.broken import MISSING, Path, break_at
from tests.support.fleet_run import GivesByChance, Scripted, load
from tests.support.toy_run import RUN, to_the_end, told
from tests.support.toy_world import small_scenario
from tests.support.yard import FLEET, a_task, a_vehicle, yard

THE_TASKS = (
    a_task("T0", "N2", "N0"),
    a_task("T1", "N2", "N1"),
    a_task("T2", "N0", "N1"),
    a_task("T3", "N1", "N3"),
    a_task("T4", "N2", "N1"),
)
THE_FLEET = (*FLEET, a_vehicle("V3", "N2", 16.0))


def an_outage(event_id: str, charger_id: str, start: float, duration: float = 10.0) -> Disturbance:
    return Disturbance(
        event_id,
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(start),
        Minutes(duration),
        charger_id,
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


def through_json(data: object) -> Any:
    return json.loads(json.dumps(data))


def by_name(make_run: Callable[[], SimEngine]) -> str:
    return make_run.__name__


# --- runs stopped where the world has something of everything -----------------------------------


def the_rich_run() -> SimEngine:
    """Stopped at minute 80, as the policy has been asked about an outage that has just begun.

    Four vehicles were sent to C2 at the start, one after another: V1 charged
    from 2 to 24 and did its task; V0 charged from 24, and was to 88; V2 was
    to charge from 88 to 152 and V3 from 152 to 216. C2 goes out from 80 to
    90: the charge under way is cut off, the one V2 waited for is cancelled
    and its task given back, and those of V1 and V3 are not touched. V1, free
    since 40.5, is then given two tasks more.
    """
    engine = load(
        yard(THE_TASKS, vehicles=THE_FLEET),
        Scripted(
            {
                1: [
                    Assign("V1", "T2", "C2"),
                    Assign("V0", "T0", "C2"),
                    Assign("V2", "T1", "C2"),
                    Assign("V3", "T4", "C2"),
                ],
                2: [Assign("V1", "T3"), Assign("V1", "T0")],
            }
        ),
    )
    engine.step_to()
    engine.inject(an_outage("D1", "C2", 80.0))
    engine.step_to()
    return engine


def the_run_on_its_way() -> SimEngine:
    """Stopped at minute 3, with V0 on a way to a charger that was taken from it."""
    engine = load(yard((a_task("T0", "N2", "N0"),)), Scripted({1: [Assign("V0", "T0", "C2")]}))
    engine.step_to()
    engine.inject(an_outage("D1", "C2", 2.0, 8.0))
    engine.step_to(Minutes(3.0), stop_at_decision_point=False)
    return engine


def the_hand_over_run() -> SimEngine:
    """Stopped at minute 30, with one vehicle charging and another waiting for the charger."""
    engine = load(
        yard(
            (a_task("T0", "N2", "N0"), a_task("T1", "N2", "N1")),
            vehicles=(a_vehicle("V0", "N0", 20.0), a_vehicle("V3", "N2", 16.0)),
            chargers=(("C2", "N2"),),
        ),
        Scripted({1: [Assign("V0", "T0", "C2"), Assign("V3", "T1", "C2")]}),
    )
    engine.step_to()
    engine.step_to(Minutes(30.0), stop_at_decision_point=False)
    return engine


STOPPED: tuple[Callable[[], SimEngine], ...] = (the_rich_run, the_run_on_its_way, the_hand_over_run)


def saved_world_of(make_run: Callable[[], SimEngine]) -> tuple[SimScenario, dict[str, Any]]:
    """The scenario of a run stopped by `make_run`, and the world it keeps, as JSON has it."""
    engine = make_run()
    return engine.scenario, through_json(engine.export_state())["world"]


def read_into(scenario: SimScenario, saved: object) -> FleetWorld:
    """A world of `scenario` as it was saved: read into a world that has just been made."""
    world = FleetWorld(scenario)
    world.restore(copy.deepcopy(saved))
    return world


# --- what is saved is what is read back -----------------------------------------------------------


@pytest.mark.parametrize("make_run", STOPPED, ids=by_name)
def test_what_the_world_keeps_is_json_and_is_read_back_as_it_was(make_run: Any) -> None:
    scenario, saved = saved_world_of(make_run)
    assert through_json(FleetWorld(scenario).to_json()) != saved

    world = read_into(scenario, saved)

    assert through_json(world.to_json()) == saved


def a_standing(node: str, soc_kwh: float, from_min: float) -> dict[str, object]:
    return {"node_id": node, "soc_kwh": soc_kwh, "from_min": from_min}


def test_what_the_world_saves_of_itself() -> None:
    _, saved = saved_world_of(the_rich_run)

    assert set(saved) == {
        "now",
        "decision",
        "bookings",
        "vehicles",
        "tasks",
        "chargers",
        "disturbances",
        "active_disturbances",
        "dynamic_tasks",
        "provenance",
    }
    assert (saved["now"], saved["decision"], saved["bookings"]) == (80.0, 2, 4)

    vehicles = saved["vehicles"]
    assert [one["vehicle_id"] for one in vehicles] == ["V0", "V1", "V2", "V3"]
    assert [one["activity"] for one in vehicles] == ["idle", "idle", "idle", "queued"]
    # V0 is said by what it had when its charge was cut off: a battery is said
    # again from its charge on.
    assert [one["level"] for one in vehicles] == ["ok", "ok", "critical", "critical"]
    assert [one["quality"] for one in vehicles] == ["valid"] * 4
    assert [one["charger_id"] for one in vehicles] == [None, None, None, "C2"]
    assert [one["on_the_way"] for one in vehicles] == [None] * 4
    assert [len(one["work"]) for one in vehicles] == [0, 2, 0, 1]
    # Cut off at 80 with what it had been given in 56 minutes; free from where it stands.
    assert vehicles[0]["stands"] == a_standing("N2", 72.0, 80.0)
    assert vehicles[0]["when_free"] == a_standing("N2", 72.0, 80.0)
    assert vehicles[1]["stands"] == a_standing("N1", 73.0, 40.5)
    assert vehicles[1]["when_free"] == a_standing("N0", 61.0, 112.0)
    # V2 stood at the charger from minute 2, and is left idle there at 80.
    assert vehicles[2]["stands"] == a_standing("N2", 16.0, 2.0)
    assert vehicles[2]["when_free"] == a_standing("N2", 16.0, 80.0)
    assert vehicles[3]["stands"] == a_standing("N2", 16.0, 0.0)
    assert vehicles[3]["when_free"] == a_standing("N1", 77.0, 228.5)

    work = vehicles[1]["work"]
    assert [one["assignment"]["task_id"] for one in work] == ["T3", "T0"]
    # The label of the outage comes between those of the two decision points.
    assert [one["tag"] for one in work] == ["a10", "a11"]
    assert [one["charge"] for one in work] == [None, None]
    assert set(work[0]) == {
        "assignment",
        "stood_kwh",
        "charge",
        "to_origin",
        "loaded",
        "tag",
        "free",
    }
    assert work[1]["to_origin"]["from_node"] == "N3"
    assert work[1]["loaded"]["leaves_with_kwh"] == 65.0
    assert work[1]["free"] == a_standing("N0", 61.0, 112.0)
    kept = vehicles[3]["work"][0]
    assert kept["tag"] == "a7"
    assert set(kept["charge"]) == {
        "plan",
        "to_charger",
        "charged_kwh",
        "ends_with",
        "place",
        "way",
    }
    assert (
        kept["charge"]["plan"]
        == kept["assignment"]["charge"]
        == {
            "charger_id": "C2",
            "arrive_min": 0.0,
            "start_min": 152.0,
            "end_min": 216.0,
            "wait_min": 152.0,
            "energy_kwh": 64.0,
            "soc_before_pct": 16.0,
            "soc_after_pct": 80.0,
        }
    )
    assert kept["charge"]["to_charger"]["arrives_with_kwh"] == 16.0
    assert (kept["charge"]["charged_kwh"], kept["charge"]["ends_with"]) == (
        80.0,
        "target_reached",
    )
    assert (kept["charge"]["place"], kept["charge"]["way"]) == (4, "a8")

    tasks = saved["tasks"]
    assert [one["status"] for one in tasks] == [
        "assigned",
        "released",
        "completed",
        "assigned",
        "assigned",
    ]
    assert tasks[0] == {
        "task_id": "T0",
        "status": "assigned",
        "vehicle_id": "V1",
        "planned_start_min": 97.0,
        "planned_finish_min": 112.0,
    }
    assert tasks[1] == {
        "task_id": "T1",
        "status": "released",
        "vehicle_id": None,
        "planned_start_min": None,
        "planned_finish_min": None,
    }
    assert tasks[2]["vehicle_id"] == "V1"
    assert (tasks[3]["planned_start_min"], tasks[3]["planned_finish_min"]) == (80.0, 95.0)
    assert (tasks[4]["vehicle_id"], tasks[4]["planned_finish_min"]) == ("V3", 228.5)

    chargers = saved["chargers"]
    assert [one["charger_id"] for one in chargers] == ["C0", "C2"]
    assert [one["status"] for one in chargers] == ["available", "out_of_service"]
    assert (chargers[0]["bookings"], chargers[0]["outages"]) == ([], {})
    c2 = chargers[1]
    assert [
        (one["booking_id"], one["vehicle_id"], one["task_id"], one["status"])
        for one in c2["bookings"]
    ] == [
        ("R1", "V1", "T2", "completed"),
        ("R2", "V0", "T0", "completed"),
        ("R3", "V2", "T1", "cancelled"),
        ("R4", "V3", "T4", "active"),
    ]
    # Cancelled before it began: the stretch kept for it is still what it was promised.
    assert c2["bookings"][2]["window"] == {"start_min": 88.0, "end_min": 152.0}
    assert c2["bookings"][2]["plan_version"] == 1
    assert c2["outages"] == {"D1": {"start_min": 80.0, "end_min": 90.0}}

    assert saved["disturbances"] == [THE_DISTURBANCE]
    assert json.dumps(saved)


def test_the_way_a_vehicle_is_left_on_is_saved_and_read_back() -> None:
    scenario, saved = saved_world_of(the_run_on_its_way)
    v0 = saved["vehicles"][0]

    assert (v0["activity"], v0["work"], v0["charger_id"]) == ("moving_empty", [], None)
    assert v0["when_free"] == a_standing("N2", 16.0, 4.0)
    assert v0["on_the_way"] == A_WAY

    world = read_into(scenario, saved)

    on_the_way = world.vehicles["V0"].on_the_way
    assert on_the_way is not None
    assert (on_the_way.to_node, on_the_way.arrive_min, on_the_way.arrives_with_kwh) == (
        "N2",
        Minutes(4.0),
        16.0,
    )
    assert world.vehicles["V0"].activity is Activity.MOVING_EMPTY
    assert world.vehicles["V0"].when_free.from_min == Minutes(4.0)


def test_a_run_taken_up_from_a_saved_world_goes_on_as_it_would_have() -> None:
    scenario = yard((*THE_TASKS, a_task("T5", "N0", "N3"), a_task("T6", "N3", "N2")))
    outage = an_outage("D1", "C2", 30.0)
    as_whole = load(scenario, GivesByChance())
    said_whole = list(as_whole.step_to().events) + list(as_whole.inject(outage))
    said_whole += to_the_end(as_whole).events

    stopped = load(scenario, GivesByChance())
    said_before = list(stopped.step_to().events) + list(stopped.inject(outage))
    said_before += list(stopped.step_to(Minutes(20.0), stop_at_decision_point=False).events)
    state = through_json(stopped.export_state())

    again = SimEngine.resume(scenario, FleetWorld(scenario), GivesByChance(), state)

    assert (again.run_id, again.now, again.outcome) == (RUN, Minutes(20.0), None)
    said = said_before + to_the_end(again).events
    assert len(said_whole) > 50
    assert told(said) == told(said_whole)
    assert [one.payload for one in said] == [one.payload for one in said_whole]
    assert json.dumps(again.export_state(), sort_keys=True) == json.dumps(
        as_whole.export_state(), sort_keys=True
    )


def test_a_world_saved_on_one_scenario_is_not_read_on_another() -> None:
    _, saved = saved_world_of(the_rich_run)
    fewer = yard(THE_TASKS, vehicles=FLEET)

    # Read vehicle by vehicle, the first that is not in the scenario is named.
    with pytest.raises(BrokenState) as broken:
        read_into(fewer, saved)
    assert str(broken.value) == (
        "V3 is the vehicle_id of vehicle 4 of the world, and is no vehicle of scenario YARD"
    )
    with pytest.raises(BrokenState):
        read_into(small_scenario(), saved)


def test_what_is_read_back_goes_on_being_a_world() -> None:
    """A world read back is not a picture of one.

    It has the entities of the scenario, and their ways of behaving.
    """
    scenario, saved = saved_world_of(the_rich_run)

    world = read_into(scenario, saved)

    v3 = world.vehicles["V3"]
    assert v3.task_id == "T4"
    charge = v3.work[0].charge
    assert charge is not None
    assert charge.plan.charger_id == "C2"
    assert v3.soc_pct == pytest.approx(16.0)
    assert v3.state_when_free().node_id == "N1"
    assert v3.charger_id == "C2"
    assert world.tasks["T2"].status is TaskStatus.COMPLETED
    assert (world.tasks["T0"].vehicle_id, world.tasks["T1"].status) == (
        "V1",
        TaskStatus.RELEASED,
    )
    c2 = world.chargers["C2"]
    assert c2.status is ChargerStatus.OUT_OF_SERVICE
    assert c2.is_out(Minutes(85.0))
    assert not c2.is_out(Minutes(90.0))
    assert [one.booking_id for one in c2.active()] == ["R4"]
    assert c2.busy_until_min() == Minutes(216.0)
    assert [one.event_id for one in world.let_in.values()] == ["D1"]
    assert world.let_in["D1"].target_id == "C2"
    assert (world.now, world.decision, world.bookings) == (Minutes(80.0), 2, 4)


# --- a saved world with something missing ---------------------------------------------------------


def leaves_of(data: object, where: Path = ()) -> Iterator[Path]:
    """The path of every value of `data`: a value, or a container with nothing in it."""
    if isinstance(data, dict):
        if not data:
            yield where
        for name, one in data.items():
            yield from leaves_of(one, (*where, name))
    elif isinstance(data, list):
        if not data:
            yield where
        for at, one in enumerate(data):
            yield from leaves_of(one, (*where, at))
    else:
        yield where


def paths_of(data: object) -> list[Path]:
    return list(leaves_of(data))


def altered(data: Any, path: Path, value: object) -> Any:
    """`data` with `value` where `path` leads, taken away when it is `MISSING`.

    Copied along the path only: what the path does not lead to is had in
    common with `data`, and is never written to.
    """
    if not path:
        return value
    first, rest = path[0], path[1:]
    the_copy: Any = dict(data) if isinstance(first, str) else list(data)
    if rest:
        the_copy[first] = altered(the_copy[first], rest, value)
    elif value is MISSING:
        del the_copy[first]
    else:
        the_copy[first] = value
    return the_copy


@pytest.mark.parametrize("make_run", STOPPED, ids=by_name)
def test_every_value_of_a_saved_world_is_needed_to_read_it_back(make_run: Any) -> None:
    scenario, saved = saved_world_of(make_run)
    paths = paths_of(saved)
    assert len(paths) > 50, make_run.__name__

    for path in paths:
        world = FleetWorld(scenario)
        before = world.to_json()
        with pytest.raises(BrokenState):
            world.restore(altered(saved, path, MISSING))
        assert world.to_json() == before


JUNK = (None, "x", "", [], {}, True, False, 0, -1, 1.5, "moving_empty")


@pytest.mark.parametrize("make_run", STOPPED, ids=by_name)
def test_a_value_that_is_not_what_the_kernel_wrote_is_never_anything_but_a_broken_state(
    make_run: Any,
) -> None:
    scenario, saved = saved_world_of(make_run)
    fresh = FleetWorld(scenario).to_json()
    looked_at = 0
    refused = 0

    for path in paths_of(saved):
        for value in JUNK:
            broken = altered(saved, path, value)
            world = FleetWorld(scenario)
            try:
                world.restore(broken)
            except BrokenState:
                refused += 1
                assert world.to_json() == fresh
            except Exception as error:
                raise AssertionError(f"{path} set to {value!r} raised {error!r}") from error
            # Taken for a world, it has to be one that can be saved and read back again.
            read_into(scenario, through_json(world.to_json()))
            looked_at += 1

    assert looked_at > 800
    assert refused > looked_at // 2


def test_a_number_that_is_not_one_cannot_be_in_a_saved_world() -> None:
    scenario, saved = saved_world_of(the_rich_run)
    for value in (float("nan"), float("inf"), float("-inf")):
        broken = copy.deepcopy(saved)
        broken["now"] = value
        with pytest.raises(BrokenState) as broken_state:
            read_into(scenario, broken)
        assert str(broken_state.value) == (
            f"the minute of the world is {value} in the saved state; it has to be a finite number"
        )


def test_the_saved_world_has_to_be_an_object_and_its_parts_what_they_are() -> None:
    scenario, saved = saved_world_of(the_rich_run)
    for value in (None, [], "the world", 7.5):
        with pytest.raises(BrokenState) as broken_state:
            read_into(scenario, value)
        assert str(broken_state.value) == (
            f"the world of the run is {value!r} in the saved state; it has to be an object"
        )
    for path, value, said in (
        (
            ("vehicles",),
            {},
            "the vehicles of the world is {} in the saved state; it has to be an array",
        ),
        (
            ("tasks",),
            "T0",
            "the tasks of the world is 'T0' in the saved state; it has to be an array",
        ),
        (
            ("now",),
            "80",
            "the minute of the world is '80' in the saved state; it has to be a finite number",
        ),
        (
            ("decision",),
            2.5,
            "the decision point the world was last shown is 2.5 in the saved state;"
            " it has to be an integer",
        ),
        (
            ("bookings",),
            True,
            "how many bookings the world has made is True in the saved state;"
            " it has to be an integer",
        ),
        (
            ("vehicles", 0),
            "V0",
            "vehicle 1 of the world is 'V0' in the saved state; it has to be an object",
        ),
        (
            ("vehicles", 2, "stands", "soc_kwh"),
            "16",
            "the soc_kwh of the stands of vehicle 3 of the world is '16' in the saved state;"
            " it has to be a finite number",
        ),
        (
            ("vehicles", 3, "activity"),
            "waiting",
            "the activity of vehicle 4 of the world is 'waiting' in the saved state;"
            " it is one of 'idle', 'moving_empty', 'moving_loaded', 'handling', 'queued',"
            " 'charging', 'unavailable', 'quarantined'",
        ),
    ):
        broken = copy.deepcopy(saved)
        break_at(broken, path, value)
        with pytest.raises(BrokenState) as broken_state:
            read_into(scenario, broken)
        assert str(broken_state.value) == said, path


# --- a saved world that does not hold together ----------------------------------------------------


def broken_at(path: Path, value: object) -> Callable[[dict[str, Any]], None]:
    def break_it(saved: dict[str, Any]) -> None:
        break_at(saved, path, value)

    return break_it


def swapped(name: str) -> Callable[[dict[str, Any]], None]:
    def break_it(saved: dict[str, Any]) -> None:
        rows = saved[name]
        rows[0], rows[1] = rows[1], rows[0]

    return break_it


def without(name: str, at: int) -> Callable[[dict[str, Any]], None]:
    def break_it(saved: dict[str, Any]) -> None:
        del saved[name][at]

    return break_it


A_WAY: dict[str, object] = {
    "from_node": "N0",
    "to_node": "N2",
    "depart_min": 0.0,
    "arrive_min": 4.0,
    "distance_km": 2.0,
    "travel_min": 4.0,
    "energy_kwh": 4.0,
    "leaves_with_kwh": 20.0,
    "arrives_with_kwh": 16.0,
}
THE_DISTURBANCE: dict[str, object] = {
    "event_id": "D1",
    "event_type": "charger_outage",
    "start_min": 80.0,
    "duration_min": 10.0,
    "target_id": "C2",
    "magnitude": 1.0,
    "unit": "charger_count",
}
A_CHARGE_PLAN: dict[str, object] = {
    "charger_id": "C2",
    "arrive_min": 0.0,
    "start_min": 152.0,
    "end_min": 216.0,
    "wait_min": 152.0,
    "energy_kwh": 64.0,
    "soc_before_pct": 16.0,
    "soc_after_pct": 80.0,
}
NOT_IN_ORDER = (
    "the vehicles, the tasks or the chargers of the world are not those of scenario YARD,"
    " each once and in its order"
)
ON_A_WAY_IT_CANNOT_BE_ON = "vehicle V0 is said to be on its way to a charger that was taken from it"

# What is broken in a saved world, and what the world says of it.
INCONSISTENT: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
    "the vehicles are not in the order of the scenario": (swapped("vehicles"), NOT_IN_ORDER),
    "a task is missing": (without("tasks", 4), NOT_IN_ORDER),
    "a charger is missing": (without("chargers", 1), NOT_IN_ORDER),
    "a vehicle that is not in the scenario": (
        broken_at(("vehicles", 0, "vehicle_id"), "V9"),
        "V9 is the vehicle_id of vehicle 1 of the world, and is no vehicle of scenario YARD",
    ),
    "a task that is not in the scenario": (
        broken_at(("tasks", 0, "task_id"), "T9"),
        "T9 is the task_id of task 1 of the world, and is no task of scenario YARD",
    ),
    "a charger that is not in the scenario": (
        broken_at(("chargers", 0, "charger_id"), "C9"),
        "C9 is the charger_id of charger 1 of the world, and is no charger of scenario YARD",
    ),
    "a task given to a vehicle that is not in the scenario": (
        broken_at(("tasks", 3, "vehicle_id"), "V9"),
        "V9 is named by the vehicle_id of task T3, and is no vehicle of scenario YARD",
    ),
    "work said to be for another vehicle": (
        broken_at(("vehicles", 1, "work", 1, "assignment", "vehicle_id"), "V2"),
        "the work given to vehicle V1 for task T0 is said to be for vehicle V2",
    ),
    "work for a task that is not in the scenario": (
        broken_at(("vehicles", 1, "work", 1, "assignment", "task_id"), "T9"),
        "T9 is named by the work given to vehicle V1 for task T9, and is no task of scenario YARD",
    ),
    "work by way of a charger that is not in the scenario": (
        broken_at(("vehicles", 3, "work", 0, "assignment", "charge", "charger_id"), "C9"),
        "C9 is named by the work given to vehicle V3 for task T4,"
        " and is no charger of scenario YARD",
    ),
    "a vehicle said to be heading for a charger that is not in the scenario": (
        broken_at(("vehicles", 3, "charger_id"), "C9"),
        "C9 is named by the charger_id of vehicle V3, and is no charger of scenario YARD",
    ),
    "a charge kept that the plan has nothing of": (
        broken_at(("vehicles", 3, "work", 0, "charge"), None),
        "the work given to vehicle V3 for task T4 is planned with a charge and kept without one,"
        " or the other way round",
    ),
    "a charge planned that nothing is kept of": (
        broken_at(("vehicles", 1, "work", 1, "assignment", "charge"), A_CHARGE_PLAN),
        "the work given to vehicle V1 for task T0 is planned with a charge and kept without one,"
        " or the other way round",
    ),
    "a booking for a vehicle that is not in the scenario": (
        broken_at(("chargers", 1, "bookings", 3, "vehicle_id"), "V9"),
        "V9 is named by the vehicle_id of booking R4, and is no vehicle of scenario YARD",
    ),
    "a booking for a task that is not in the scenario": (
        broken_at(("chargers", 1, "bookings", 3, "task_id"), "T9"),
        "T9 is named by the task_id of booking R4, and is no task of scenario YARD",
    ),
    "two disturbances with one identifier": (
        broken_at(("disturbances",), [THE_DISTURBANCE, THE_DISTURBANCE]),
        "two disturbances let into the world share an identifier",
    ),
    "a charger out for a disturbance that was not let in": (
        broken_at(("chargers", 0, "outages"), {"D9": {"start_min": 80.0, "end_min": 90.0}}),
        "charger C0 is said to be out of service for D9, which was not let in for it",
    ),
    "a charger out for a disturbance let in for another": (
        broken_at(("chargers", 0, "outages"), {"D1": {"start_min": 80.0, "end_min": 90.0}}),
        "charger C0 is said to be out of service for D1, which was not let in for it",
    ),
    "a disturbance let in that no charger is said to be out for": (
        broken_at(("chargers", 1, "outages"), {}),
        "disturbance D1 is let in, and charger C2 is not said to be out of service for it",
    ),
    "a vehicle said to be on a way while it stands": (
        broken_at(("vehicles", 0, "on_the_way"), A_WAY),
        ON_A_WAY_IT_CANNOT_BE_ON + ", and is idle",
    ),
}


@pytest.mark.parametrize("what", sorted(INCONSISTENT), ids=str)
def test_a_saved_world_that_does_not_hold_together_is_not_read_and_the_world_stands(
    what: str,
) -> None:
    break_it, said = INCONSISTENT[what]
    scenario, saved = saved_world_of(the_rich_run)
    break_it(saved)

    world = the_rich_run().world
    assert isinstance(world, FleetWorld)
    before = through_json(world.to_json())
    assert before != through_json(FleetWorld(scenario).to_json())
    with pytest.raises(BrokenState) as broken:
        world.restore(saved)
    assert str(broken.value) == said
    assert through_json(world.to_json()) == before


def test_a_world_that_cannot_be_read_in_leaves_the_one_it_is_read_into_as_it_was() -> None:
    engine = the_rich_run()
    world = engine.world
    assert isinstance(world, FleetWorld)
    before = through_json(world.to_json())
    _, saved = saved_world_of(the_rich_run)
    break_at(saved, ("vehicles", 1, "work", 1, "free", "soc_kwh"), MISSING)

    with pytest.raises(BrokenState) as broken:
        world.restore(saved)
    assert str(broken.value) == (
        "the free of work 2 given to vehicle 2 of the world has no soc_kwh in the saved state"
    )
    assert through_json(world.to_json()) == before
    assert world.vehicles["V1"].work[1].free.soc_kwh == pytest.approx(61.0)
    assert world.chargers["C2"].status is ChargerStatus.OUT_OF_SERVICE
    assert len(world.vehicles["V3"].work) == 1
