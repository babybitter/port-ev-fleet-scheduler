"""Running the world of vehicles, tasks and chargers, for its tests.

The policies are as small as can be and still be policies: they are shown the
run, they may ask what would come of anything, and then they ask for what they
want. Whatever they leave to chance comes from the run.

``Kept`` stands in for the engine's line where a test tells a world of an event
by hand: it keeps what the world says, puts on the queue and drops, and does
nothing with any of it.

``played_out`` starts a run, lets disturbances into it at once and steps it to
the end of the shift; ``stream`` is what a run says as three things a line.
``plans_of`` steps a run to the end of the shift and keeps what each task was
last given.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from portev.domain import Minutes
from portev.sim import (
    Action,
    Assign,
    Assignment,
    DecisionContext,
    Dispatcher,
    Disturbance,
    Event,
    EventDraft,
    FleetWorld,
    GiveUp,
    Observation,
    Queueing,
    Refused,
    SimEngine,
    SimScenario,
    TaskStatus,
    load_scenario,
)
from tests.support.scenarios import SCENARIO_IDS, contract_of
from tests.support.toy_run import RUN, SEED, to_the_end


def that_can_be_given(obs: Observation) -> list[str]:
    """The tasks known and given to no vehicle, the one released first before the others."""
    return [
        view.task_id
        for view in sorted(
            (
                view
                for view in obs.tasks.values()
                if view.status in (TaskStatus.PENDING, TaskStatus.RELEASED)
            ),
            key=lambda view: (view.task.release_min, view.task.priority, view.task_id),
        )
    ]


@dataclass
class Scripted:
    """Asks, at each decision point of the run, for what is written down for its number.

    Nothing is asked for at a decision point that has no number in `asks`. The
    first decision point of a run is 1. A policy is asked again and again at
    one decision point until it asks for nothing: what is written down for a
    decision point is asked for once there, and for nothing after.
    """

    asks: Mapping[int, Sequence[Action]]
    given_at: set[int] = field(default_factory=set)
    name: str = "fcfs_baseline"
    version: str = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        at = obs.moment.decision
        if at in self.given_at:
            return []
        self.given_at.add(at)
        return list(self.asks.get(at, ()))


class GivesToTheFirst:
    """Gives every task that can be given to the first vehicle that can do it, and leaves the rest.

    Straight when that can be done, and otherwise by way of each charger in
    turn; by a charger first when told so.
    """

    def __init__(self, *, charge_first: bool = False) -> None:
        self.charge_first = charge_first
        self.name = "rolling_heuristic"
        self.version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        asks: list[Action] = []
        for task_id in that_can_be_given(obs):
            found = None
            for vehicle_id in sorted(obs.vehicles):
                for charger_id in self._ways(obs):
                    ask = Assign(vehicle_id, task_id, charger_id, rationale="the first that can")
                    if not isinstance(ctx.preview(ask), Refused):
                        found = ask
                        break
                if found is not None:
                    break
            asks.append(
                found or GiveUp(task_id, "no_feasible_vehicle", "no vehicle can do it"),
            )
        return asks

    def _ways(self, obs: Observation) -> list[str | None]:
        chargers = sorted(obs.chargers)
        return [*chargers, None] if self.charge_first else [None, *chargers]


@dataclass
class GivesByChance:
    """Gives every task that can be given as a lot decides among what can be done.

    What the lot leaves, that cannot be done, is left without a vehicle. The lot
    is the run's, so that the same run makes the same choices twice.
    """

    stream: str = "chance"
    name: str = "rl_policy"
    version: str = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        lot = ctx.rng(self.stream)
        asks: list[Action] = []
        for task_id in that_can_be_given(obs):
            found = None
            vehicles = sorted(obs.vehicles)
            lot.shuffle(vehicles)
            for vehicle_id in vehicles:
                chargers: list[str | None] = [None, *sorted(obs.chargers)]
                lot.shuffle(chargers)
                for charger_id in chargers:
                    ask = Assign(vehicle_id, task_id, charger_id, rationale="the lot fell on it")
                    if not isinstance(ctx.preview(ask), Refused):
                        found = ask
                        break
                if found is not None:
                    break
            asks.append(
                found or GiveUp(task_id, "no_feasible_vehicle", "the lot left nothing"),
            )
        return asks


@dataclass
class Kept:
    """The engine's line on paper: what a world said, put on the queue and dropped.

    A tag that was dropped is dropped for good, as in the queue of the engine:
    nothing more goes on the queue under it.
    """

    now: Minutes = field(default=Minutes(0.0))
    said: list[EventDraft] = field(default_factory=list)
    queue: list[tuple[EventDraft, int, str | None]] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)
    labels: int = 0

    def later(self, draft: EventDraft, order: int = 0, *, tag: str | None = None) -> None:
        if tag is not None and tag in self.dropped:
            return
        self.queue.append((draft, order, tag))

    def say(self, type: str, entity: str, payload: Mapping[str, object]) -> None:
        self.said.append(EventDraft(self.now, type, entity, payload))

    def drop(self, tag: str) -> None:
        self.dropped.append(tag)

    def label(self) -> str:
        self.labels += 1
        return f"a{self.labels}"

    def said_types(self) -> list[str]:
        return [draft.type for draft in self.said]


def load(
    scenario: SimScenario,
    policy: Dispatcher,
    *,
    world: FleetWorld | None = None,
    queueing: Queueing = Queueing.TAIL,
    seed: int = SEED,
    **options: Any,
) -> SimEngine:
    """A run on the scenario with the world of vehicles, tasks and chargers, ready to start."""
    the_world = FleetWorld(scenario, queueing=queueing) if world is None else world
    return SimEngine.load(scenario, the_world, policy, run_id=RUN, seed=seed, **options)


def played_out(engine: SimEngine, *at_once: Disturbance) -> list[Event]:
    """Start the run, let `at_once` into it at once, and step it to the end of the shift.

    Everything the run says, from its start to its end.
    """
    events = list(engine.step_to(Minutes(0.0)).events)
    for disturbance in at_once:
        events.extend(engine.inject(disturbance))
    events.extend(to_the_end(engine).events)
    return events


def stream(events: Sequence[Event]) -> list[tuple[float, str, str]]:
    """What is said, in order: the minute of each event, its type and what it is about."""
    return [(round(event.t, 6), event.type, event.entity) for event in events]


def plans_of(engine: SimEngine) -> dict[str, Assignment]:
    """Step the run to the end of the shift, and keep what each task was last given.

    A task given back and given again is kept as it was last given: that is
    the plan the run ended on.
    """
    plans: dict[str, Assignment] = {}
    while not (step := engine.step_to()).finished:
        for record in step.decisions:
            if isinstance(record.outcome, Assignment):
                plans[record.outcome.task_id] = record.outcome
    return plans


def the_scenarios(tables: Mapping[str, list[dict[str, str]]]) -> list[SimScenario]:
    """Every scenario of the data set as the kernel takes it, S001 first.

    Each is read the way the worker hands a scenario to the kernel: through
    the scenario contract.
    """
    return [load_scenario(contract_of(scenario_id, tables)) for scenario_id in SCENARIO_IDS]
