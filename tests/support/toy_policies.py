"""Policies for the tests of the simulation kernel.

They are as small as a policy can be. What they have in common with real ones
is the contract with the kernel: what they are shown, what they may ask for,
and that whatever they leave to chance comes from the run. The last few are
made to misbehave, each in one way, to see what the engine does with it.

A policy keeps nothing between two decision points that changes what it
answers. What is kept here is only for a test to read.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from portev.sim import (
    Action,
    Assign,
    Candidate,
    DecisionContext,
    GiveUp,
    Observation,
    SimScenario,
    TaskStatus,
    TaskView,
)


def waiting_tasks(obs: Observation) -> list[TaskView]:
    """The tasks released and not given, the one that has waited longest first."""
    return sorted(
        (view for view in obs.tasks.values() if view.status is TaskStatus.RELEASED),
        key=lambda view: (view.task.release_min, view.task_id),
    )


@dataclass
class ByLot:
    """Gives the task that has waited longest to a vehicle picked by lot."""

    stream: str = "lot"
    asked: int = 0
    name: str = "rolling_heuristic"
    version: str = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.asked += 1
        waiting = waiting_tasks(obs)
        if not waiting:
            return []
        task_id = waiting[0].task_id
        vehicles = sorted(obs.vehicles)
        chosen = ctx.rng(self.stream).choice(vehicles)
        for vehicle_id in vehicles:
            if vehicle_id == chosen:
                continue
            other = Assign(vehicle_id, task_id, rationale="the lot did not fall on it")
            ctx.consider(Candidate(other, ctx.preview(other)))
        return [Assign(chosen, task_id, rationale=f"the lot fell on {chosen}")]


@dataclass
class WritesDown:
    """Is asked, asks for nothing, and keeps what it was shown."""

    shown: list[Observation] = field(default_factory=list)
    name: str = "fcfs_baseline"
    version: str = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        self.shown.append(obs)
        return []


class DoesNothing:
    """Is asked, and asks for nothing."""

    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        return []


@dataclass
class LooksThenGives:
    """Keeps what it is shown, and gives the task that has waited longest to V0."""

    shown: list[Observation] = field(default_factory=list)
    name = "rolling_heuristic"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.shown.append(obs)
        waiting = waiting_tasks(obs)
        return [] if not waiting else [Assign("V0", waiting[0].task_id)]


@dataclass
class LooksAround:
    """At the first decision point asks what would come of a few things, and keeps the answers."""

    found: dict[str, Any] = field(default_factory=dict)
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        if obs.moment.decision == 1:
            self.found = {
                "now": obs.now,
                "task": obs.tasks["T0"].status,
                "plan": ctx.preview(Assign("V0", "T0")),
                "nothing": ctx.preview(GiveUp("T0", "none")),
                "refused": ctx.preview(Assign("V0", "T5")),
            }
            self.found["task_after"] = obs.tasks["T0"].status
        return []


@dataclass
class UsesTheContext:
    """Keeps what it is given besides the observation."""

    scenario: SimScenario | None = None
    config: Mapping[str, object] | None = None
    same_stream: bool = False
    lot: float | None = None
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        if self.scenario is None:
            self.scenario = ctx.scenario
            self.config = ctx.config
            self.same_stream = ctx.rng("lot") is ctx.rng("lot")
            self.lot = ctx.rng("lot").random()
        return []


@dataclass
class LooksAndStops:
    """Says it looked at one possibility before its only ask, and nothing after."""

    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.asked += 1
        if self.asked == 1:
            looked = Assign("V0", "T0")
            ctx.consider(Candidate(looked, ctx.preview(looked), 1.0))
            return [Assign("V1", "T0")]
        ctx.consider(Candidate(Assign("V0", "T1"), None))
        return []


class GivesUp:
    """Leaves the task that has waited longest without a vehicle."""

    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[GiveUp]:
        waiting = waiting_tasks(obs)
        if not waiting:
            return []
        return [GiveUp(waiting[0].task_id, "no vehicle can do it", "nothing was left")]


class GivesUpTwice:
    """Leaves the task that has waited longest without a vehicle, and asks it once more."""

    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[GiveUp]:
        self.asked += 1
        if self.asked > 1:
            return []
        return [GiveUp("T0", "none", "the first ask"), GiveUp("T0", "again", "the second ask")]


class AsksForWhatCannotBe:
    """Asks first for what cannot be done and then for what can, and is then done."""

    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.asked += 1
        if self.asked > 1:
            return []
        return [
            Assign("V9", "T9", rationale="no such task, and no such vehicle"),
            Assign("V0", "T9", rationale="no such task"),
            Assign("V0", waiting_tasks(obs)[0].task_id, rationale="this one can be done"),
        ]


@dataclass
class AsksTimes:
    """Asks `how_many` times for what cannot be done, and then for nothing."""

    how_many: int
    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.asked += 1
        if self.asked > self.how_many:
            return []
        return [Assign("V0", "T9")]


class InBatches:
    """Asks for three things at a time, over and over."""

    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        self.asked += 1
        return [Assign("V0", "T0"), Assign("V1", "T0"), Assign("V0", "T9")]


class NeverStops:
    """Asks for the same thing over and over, refused or not."""

    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Assign]:
        return [Assign("V0", "T9", rationale="again")]


class BreaksDown:
    """Cannot answer at all."""

    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        raise RuntimeError("the policy broke down")


class Park:
    """An action of a kind the kernel has no class for.

    Whether a world can do it is the world's to say: the kernel does not look
    at the kind of an action.
    """

    kind = "park"
    task_id = None
    charger_id = None

    def __init__(self, vehicle_id: str) -> None:
        self.vehicle_id = vehicle_id

    @property
    def rationale(self) -> str:
        return "to stand aside for a while"

    def to_json(self) -> dict[str, object]:
        return {"kind": self.kind, "vehicle_id": self.vehicle_id, "rationale": self.rationale}


@dataclass
class Parks:
    """Asks once for a vehicle to stand aside."""

    asked: int = 0
    name = "fcfs_baseline"
    version = "0.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        self.asked += 1
        return [Park("V0")] if self.asked == 1 else []
