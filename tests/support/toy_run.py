"""Running the toy world, for the tests of the engine.

What a whole run on the toy scenario says is written down here once, from one
seed, so that the tests can hold the engine to it: the number of each event,
its minute, its type and what it is about.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from portev.domain import Minutes
from portev.sim import (
    DecisionPoint,
    DecisionRecord,
    Dispatcher,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    Event,
    SimEngine,
    SimScenario,
    StepResult,
)
from tests.support.toy_world import ToyWorld

SEED = 20261212
RUN = "RUN-1"
HOW_MANY_STEPS_AT_MOST = 1000

# What a whole run on the toy scenario says, from seed 5 under ``ByLot``: the
# number of each event, its minute, its type and what it is about; and which
# vehicle each task fell to by lot.
SAID = [
    (1, 0.0, "run.started", RUN),
    (2, 0.0, "task.released", "T0"),
    (3, 0.0, "task.assigned", "T0"),
    (4, 0.0, "task.started", "T0"),
    (5, 10.0, "task.released", "T1"),
    (6, 10.0, "task.released", "T2"),
    (7, 10.0, "task.completed", "T0"),
    (8, 10.0, "task.assigned", "T1"),
    (9, 10.0, "task.assigned", "T2"),
    (10, 10.0, "task.started", "T1"),
    (11, 10.0, "task.started", "T2"),
    (12, 20.0, "task.completed", "T1"),
    (13, 20.0, "task.completed", "T2"),
    (14, 200.0, "task.released", "T3"),
    (15, 200.0, "task.assigned", "T3"),
    (16, 200.0, "task.started", "T3"),
    (17, 210.0, "task.completed", "T3"),
    (18, 475.0, "task.released", "T4"),
    (19, 475.0, "task.assigned", "T4"),
    (20, 475.0, "task.started", "T4"),
    (21, 480.0, "run.finished", RUN),
]
GIVEN_TO = {"T0": "V1", "T1": "V1", "T2": "V0", "T3": "V0", "T4": "V1"}
STARTED_RUN = {"run_id": RUN, "sim_time_min": 0.0, "speed": 1.0, "policy": "rolling_heuristic"}


@dataclass
class Run:
    """A run as its steps came back."""

    engine: SimEngine
    steps: list[StepResult] = field(default_factory=list)

    @property
    def events(self) -> list[Event]:
        return [event for step in self.steps for event in step.events]

    @property
    def records(self) -> list[DecisionRecord]:
        return [record for step in self.steps for record in step.decisions]

    @property
    def points(self) -> list[DecisionPoint]:
        return [point for step in self.steps for point in step.decision_points]


def load(
    scenario: SimScenario,
    policy: Dispatcher,
    *,
    seed: int = SEED,
    world: ToyWorld | None = None,
    **options: Any,
) -> SimEngine:
    the_world = ToyWorld(scenario) if world is None else world
    return SimEngine.load(scenario, the_world, policy, run_id=RUN, seed=seed, **options)


def to_the_end(engine: SimEngine) -> Run:
    """Step an engine from where it stands to the end of the shift, a decision point at a time."""
    run = Run(engine)
    for _ in range(HOW_MANY_STEPS_AT_MOST):
        step = engine.step_to()
        run.steps.append(step)
        if step.finished:
            return run
    raise RuntimeError("the run did not come to the end of its shift")


def whole(scenario: SimScenario, policy: Dispatcher, **options: Any) -> Run:
    """A run stepped from its first minute to the end of its shift."""
    return to_the_end(load(scenario, policy, **options))


def told(events: Sequence[Event]) -> list[tuple[int, float, str, str]]:
    """What is said: the number of each event, its minute, its type and what it is about."""
    return [(event.seq, event.t, event.type, event.entity) for event in events]


def an_outage() -> Disturbance:
    """A charger out of service from minute 5 to minute 8."""
    return Disturbance(
        "TOY-D01",
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(5.0),
        Minutes(3.0),
        "TOY-C01",
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )
