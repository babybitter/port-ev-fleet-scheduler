"""The world of vehicles, tasks and chargers on the thirty scenarios of the data set.

A run on a scenario of the data set is long: forty tasks, up to ten vehicles,
queues at the chargers, batteries taken down to their reserve. Three small
policies and outages let in at random put the world through all of it, and
after every step the world is looked at whole: no battery below its reserve,
every task that is given held by the vehicle it is given to, every charger
occupied by exactly the vehicle plugged into it. And everything the run says
is an event of the contract.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from portev.contracts import parse_event
from portev.domain import Minutes
from portev.sim import (
    Activity,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FleetWorld,
    SimScenario,
    TaskStatus,
)
from tests.support.fleet_run import GivesByChance, GivesToTheFirst, load
from tests.support.toy_run import SEED, told

SEEDS = (1, 2)
"""Seeds of the lots that decide the outages: enough to bring every kind of collision about."""


def a_policy(name: str) -> Callable[[], Any]:
    """A policy by name, made afresh for each run."""
    return {
        "first": GivesToTheFirst,
        "charge first": lambda: GivesToTheFirst(charge_first=True),
        "by chance": GivesByChance,
    }[name]


def an_outage(lot: random.Random, world: FleetWorld, now: float) -> Disturbance:
    """An outage of a charger taken by lot, from so long after now, for so long."""
    return Disturbance(
        f"D{lot.randrange(1_000_000):06d}",
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(now + lot.choice([0.0, 0.5, 1.0, 3.0, 7.0])),
        Minutes(lot.choice([2.0, 5.0, 12.0, 30.0, 90.0])),
        lot.choice(sorted(world.chargers)),
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


def played(scenario: SimScenario, policy: str, seed: int) -> Iterator[tuple[FleetWorld, Any]]:
    """Step a run on `scenario` to the end of its shift, letting outages in as the lot falls.

    Yields the world and what was said with every step: of the outages let in
    before it, and of the step itself.
    """
    world = FleetWorld(scenario)
    engine = load(scenario, a_policy(policy)())
    lot = random.Random(seed * 7919 + len(policy))
    for _ in range(1000):
        # What is said of an outage as it is let in does not come with a step: it is said at once.
        said: list[Any] = []
        if engine.started and engine.outcome is None and lot.random() < 0.25:
            said += engine.inject(an_outage(lot, world, engine.now))
        step = engine.step_to()
        yield world, said + list(step.events)
        if step.finished:
            return
    raise AssertionError("the run did not come to the end of its shift")


THE_RUNS: dict[tuple[str, str, int], list[tuple[FleetWorld, list[Any]]]] = {}
"""Every run played, by scenario, policy and seed.

Played once, and looked at by every test that needs it: a run takes a moment
to play, and nothing looks at a world after its run is over.
"""


def runs_of(scenario: SimScenario, policy: str, seed: int) -> list[tuple[FleetWorld, list[Any]]]:
    """The run on `scenario` under `policy`, step by step, with the outages of the lot of `seed`."""
    key = (scenario.scenario_id, policy, seed)
    if key not in THE_RUNS:
        THE_RUNS[key] = list(played(scenario, policy, seed))
    return THE_RUNS[key]


def assert_the_world_holds(world: FleetWorld, over: bool = False) -> None:
    """That what the world keeps holds together, and that no battery is below its reserve."""
    for vehicle in world.vehicles.values():
        reserve = vehicle.vehicle.reserve_kwh
        assert vehicle.stands.soc_kwh >= reserve - 1e-9, vehicle
        assert vehicle.when_free.soc_kwh >= reserve - 1e-9, vehicle
        for worked in vehicle.work:
            ways = [worked.to_origin, worked.loaded]
            if worked.charge is not None:
                ways.append(worked.charge.to_charger)
            for way in ways:
                assert way.arrives_with_kwh >= reserve - 1e-9, (vehicle.vehicle_id, way)
            assert worked.free.soc_kwh >= reserve - 1e-9, (vehicle.vehicle_id, worked)
            task = world.tasks[worked.assignment.task_id]
            assert (task.vehicle_id, task.status) in (
                (vehicle.vehicle_id, TaskStatus.ASSIGNED),
                (vehicle.vehicle_id, TaskStatus.STARTED),
            ), (vehicle.vehicle_id, task)
        if not over and not vehicle.work and vehicle.on_the_way is None:
            assert vehicle.activity not in (
                Activity.MOVING_EMPTY,
                Activity.MOVING_LOADED,
                Activity.HANDLING,
            ), vehicle
    for task in world.tasks.values():
        if task.status in (TaskStatus.ASSIGNED, TaskStatus.STARTED):
            holder = world.vehicles[task.vehicle_id or ""]
            assert any(one.assignment.task_id == task.task_id for one in holder.work), task
    for charger in world.chargers.values():
        plugged = [
            vehicle
            for vehicle in world.vehicles.values()
            if vehicle.activity is Activity.CHARGING and vehicle.charger_id == charger.charger_id
        ]
        assert (charger.status.value == "occupied") == bool(plugged), charger
        for booking in charger.bookings:
            if booking.status.value != "active":
                continue
            holder = world.vehicles[booking.vehicle_id]
            kept = [
                one
                for one in holder.work
                if one.charge is not None
                and one.charge.plan.charger_id == charger.charger_id
                and one.assignment.task_id == booking.task_id
            ]
            assert len(kept) == 1, (booking, kept)
        # Out of service only while an outage is kept on it, and out of service
        # for as long as one of them is in effect.
        assert charger.status.value != "out_of_service" or charger.outages, charger
        assert not charger.is_out(world.now) or charger.status.value == "out_of_service", charger


def assert_every_event_is_of_the_contract(events: list[Any], scenario: SimScenario) -> None:
    for event in events:
        read = parse_event(event.to_json())
        assert read.model_dump(exclude_unset=True) == event.to_json()
        if event.type not in ("run.started", "run.finished"):
            assert 0.0 <= event.t <= scenario.shift_length_min


# --- on every scenario, under every policy, with outages by lot --------------------------------


@pytest.mark.parametrize("policy", ("first", "charge first", "by chance"))
def test_no_battery_ever_goes_below_its_reserve_and_the_world_holds_together(
    fleet_scenarios: list[SimScenario], policy: str
) -> None:
    runs = 0
    for scenario in fleet_scenarios:
        for seed in SEEDS:
            over = False
            for world, events in runs_of(scenario, policy, seed):
                over = bool(events) and events[-1].type == "run.finished"
                assert_every_event_is_of_the_contract(events, scenario)
                assert_the_world_holds(world, over=over)
            assert over, (scenario.scenario_id, policy, seed)
            runs += 1
    assert runs == 30 * len(SEEDS)


def test_something_came_of_it_charges_queues_cuts_and_cancellations(
    fleet_scenarios: list[SimScenario],
) -> None:
    """That these runs go through what the tests of the yard go through by hand."""
    types: set[str] = set()
    for scenario in fleet_scenarios:
        for policy in ("first", "charge first", "by chance"):
            for seed in SEEDS:
                for _world, events in runs_of(scenario, policy, seed):
                    types.update(one.type for one in events)
    assert {
        "task.released",
        "task.assigned",
        "task.started",
        "task.completed",
        "task.unassigned",
        "charge.queued",
        "charge.started",
        "charge.ended",
        "charge.cancelled",
        "charger.outage",
        "charger.restored",
        "vehicle.idle",
        "vehicle.departed",
        "vehicle.arrived",
        "soc.low",
        "soc.critical",
        "disturbance.injected",
        "disturbance.applied",
        "disturbance.expired",
    } <= types


# --- the same lot makes the same run -------------------------------------------------------------


@pytest.mark.parametrize("scenario_id", ("S001", "S017", "S030"))
def test_the_same_lot_makes_the_same_run_twice(
    fleet_scenarios: list[SimScenario], scenario_id: str
) -> None:
    scenario = next(one for one in fleet_scenarios if one.scenario_id == scenario_id)

    def run_once() -> tuple[list[Any], list[Any], dict[str, object]]:
        """A whole run: what it said, and the world as it is left."""
        steps = list(played(scenario, "by chance", SEED))
        world, _ = steps[-1]
        said = [one for _, events in steps for one in events]
        return told(said), [one.payload for one in said], dict(world.to_json())

    first, second = run_once(), run_once()

    assert len(first[0]) > 50
    # What it said, and the world it leaves: the same down to the last digit.
    assert first == second
