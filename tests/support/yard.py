"""A yard for the tests of the world of vehicles, tasks and chargers.

Four nodes in a row, a hop of one kilometre and two minutes between
neighbours, two and a half loaded; a charger at each end of the middle. The
numbers are round, so that what the world does can be worked out by hand
beside a test.

A vehicle holds 100 kilowatt hours and uses 2 of them for every kilometre it
drives empty, so a hop costs it 2. It keeps a reserve of 15%, needs charging at
35% and is charged to 80%. A charger delivers 60 kilowatts: a kilowatt hour a
minute. A task moves one container: 2 kilowatt hours a kilometre loaded, and 1
for handling it, which takes 10 minutes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    EdgeDirection,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    LoadClass,
    LoadRegime,
    Minutes,
    Node,
    Percent,
    Scenario,
    Task,
    TravelLeg,
    Vehicle,
    ZoneType,
)
from portev.sim import SimScenario

NODES = ("N0", "N1", "N2", "N3")
HOP_KM = Kilometres(1.0)
HOP_MIN = Minutes(2.0)
LOADED_HOP_MIN = Minutes(2.5)
CAPACITY = KilowattHours(100.0)
RESERVE = Percent(15.0)
THRESHOLD = Percent(35.0)
TARGET = Percent(80.0)
EMPTY_RATE = KilowattHoursPerKilometre(2.0)
POWER = Kilowatts(60.0)
HANDLING_MIN = Minutes(10.0)
HANDLING_KWH = KilowattHours(1.0)
LOADED_RATE = KilowattHoursPerKilometre(2.0)
A_SHIFT = Minutes(480.0)


def hops(from_node: str, to_node: str) -> float:
    return float(abs(NODES.index(from_node) - NODES.index(to_node)))


def a_task(
    task_id: str,
    origin: str,
    destination: str,
    *,
    release_min: float = 0.0,
    deadline_min: float = 100.0,
    priority: int = 2,
    handling_min: float = 10.0,
) -> Task:
    """A task between two nodes of the yard, loaded along the shortest way."""
    between = hops(origin, destination)
    return Task(
        task_id,
        Minutes(release_min),
        Minutes(deadline_min),
        priority,
        origin,
        destination,
        LoadClass.STANDARD,
        Kilometres(HOP_KM * between),
        Minutes(LOADED_HOP_MIN * between),
        Minutes(handling_min),
        LOADED_RATE,
        HANDLING_KWH,
    )


def a_vehicle(
    vehicle_id: str,
    at: str,
    soc_pct: float,
    *,
    capacity: float = 100.0,
    reserve: float = 15.0,
    threshold: float = 35.0,
    target: float = 80.0,
) -> Vehicle:
    return Vehicle(
        vehicle_id,
        at,
        Percent(soc_pct),
        KilowattHours(capacity),
        Percent(reserve),
        Percent(threshold),
        Percent(target),
        EMPTY_RATE,
    )


FLEET = (a_vehicle("V0", "N0", 20.0), a_vehicle("V1", "N1", 60.0), a_vehicle("V2", "N3", 18.0))
"""Three vehicles: V0 low at the charger C0, V1 with room for a few tasks, V2 low at N3."""
CHARGERS = (("C0", "N0"), ("C2", "N2"))


def yard(
    tasks: Sequence[Task],
    vehicles: Sequence[Vehicle] = FLEET,
    *,
    chargers: Sequence[tuple[str, str]] = CHARGERS,
    shift_length_min: Minutes = A_SHIFT,
    chargers_until: Minutes | None = None,
    chargers_from: Mapping[str, float] | None = None,
) -> SimScenario:
    """The yard with these tasks, vehicles and chargers, and nothing scheduled to go wrong.

    The chargers are there until the shift ends, or until `chargers_until`;
    from the start of the shift, or from the minute `chargers_from` names for
    each of them.
    """
    until = shift_length_min if chargers_until is None else chargers_until
    scenario = Scenario(
        scenario_id="YARD",
        seed=1,
        load_regime=LoadRegime.NORMAL,
        shift_length_min=shift_length_min,
        generation_version="yard",
        nodes=[
            Node(node, 0, number, Kilometres(float(number)), Kilometres(0.0), ZoneType.YARD)
            for number, node in enumerate(NODES)
        ],
        edges=[
            Edge(
                f"E{a}{b}",
                NODES[a],
                NODES[b],
                HOP_KM,
                HOP_MIN,
                1.0,
                EdgeDirection.BIDIRECTIONAL,
            )
            for a, b in ((0, 1), (1, 2), (2, 3))
        ],
        legs=[
            TravelLeg(
                NODES[a],
                NODES[b],
                Kilometres(HOP_KM * between),
                Minutes(HOP_MIN * between),
                Kilometres(HOP_KM * between),
                Minutes(LOADED_HOP_MIN * between),
            )
            for a in range(len(NODES))
            for b in range(len(NODES))
            if (between := hops(NODES[a], NODES[b])) or a == b
        ],
        tasks=tasks,
        vehicles=vehicles,
        stations=[ChargingStation(f"S{charger_id}", node, POWER) for charger_id, node in chargers],
        chargers=[
            Charger(
                charger_id,
                f"S{charger_id}",
                node,
                POWER,
                Minutes((chargers_from or {}).get(charger_id, 0.0)),
                until,
            )
            for charger_id, node in chargers
        ],
    )
    return SimScenario(scenario, None, (), (), ())
