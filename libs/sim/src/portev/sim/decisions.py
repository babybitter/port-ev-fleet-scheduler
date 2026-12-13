"""Where the policy is asked, and what is kept of what it answered.

A policy is asked at a decision point. It is shown the run as it stands, it
may ask what would come of anything it thinks of, and then it asks for what it
wants done. The kernel keeps a record of each thing it asked for and of the
possibilities it says it looked at, so that a decision can be explained later
by what it was chosen over.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from portev.domain import Minutes
from portev.sim.actions import Action, Outcome, Refused
from portev.sim.observation import Observation
from portev.sim.scenario import SimScenario


class Dispatcher(Protocol):
    """A policy: what decides, at every decision point, what the vehicles are given.

    A policy keeps nothing between two decision points that changes what it
    answers. Whatever it leaves to chance comes from ``DecisionContext.rng``,
    whose state is the run's and is saved with it; so a run resumed from a
    saved state, or started again from its seed, gets the same answers.
    """

    name: str
    version: str

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        """What the policy asks for now, in the order it asks for it; nothing when it is done."""
        ...


class DecisionContext(Protocol):
    """What a policy is given at a decision point, besides the observation."""

    @property
    def scenario(self) -> SimScenario:
        """The scenario the run is on: its entities, its tariff, what it has scheduled."""
        ...

    @property
    def config(self) -> Mapping[str, object] | None:
        """The configuration the run was started with, as JSON writes it."""
        ...

    def preview(self, action: Action) -> Outcome | None:
        """What would come of `action` if it were committed now. Nothing is changed.

        None for an action that has no plan, such as leaving a task without
        a vehicle; a ``Refused`` for one that cannot be done.
        """
        ...

    def consider(self, *candidates: Candidate) -> None:
        """Say that these possibilities were looked at.

        They are kept with the next action that is asked for.
        """
        ...

    def rng(self, name: str) -> random.Random:
        """The run's stream of randomness called `name`."""
        ...


@dataclass(frozen=True, slots=True)
class Candidate:
    """A possibility a policy looked at and did not take."""

    action: Action
    outcome: Outcome | None
    """What would have come of it; none when the policy did not ask."""
    score: float | None = None
    """What the policy made of it. What the number means is the policy's to say."""

    def to_json(self) -> dict[str, object]:
        return {
            "action": self.action.to_json(),
            "outcome": None if self.outcome is None else self.outcome.to_json(),
            "score": self.score,
        }


@dataclass(frozen=True, slots=True)
class DecisionRecord:
    """One thing a policy asked for at a decision point, and what came of it."""

    seq: int
    """Number of the decision in the run; the first is 1."""
    decision: int
    """The decision point it belongs to; the first is 1."""
    t: Minutes
    trigger: str
    action: Action
    outcome: Outcome | None
    """The plan asked for, or why it was refused; none for an action that asks for no plan."""
    candidates: tuple[Candidate, ...]

    @property
    def accepted(self) -> bool:
        """True unless the world refused it."""
        return not isinstance(self.outcome, Refused)

    @property
    def action_type(self) -> str:
        return self.action.kind

    @property
    def task_id(self) -> str | None:
        return self.action.task_id

    @property
    def vehicle_id(self) -> str | None:
        return self.action.vehicle_id

    @property
    def charger_id(self) -> str | None:
        return self.action.charger_id

    @property
    def rationale(self) -> str:
        return self.action.rationale

    def to_json(self) -> dict[str, object]:
        return {
            "seq": self.seq,
            "decision": self.decision,
            "t": self.t,
            "trigger": self.trigger,
            "action": self.action.to_json(),
            "outcome": None if self.outcome is None else self.outcome.to_json(),
            "candidates": [one.to_json() for one in self.candidates],
        }


@dataclass(frozen=True, slots=True)
class DecisionPoint:
    """A decision point: where the run stood, and what was asked there."""

    index: int
    """Number of the decision point in the run; the first is 1."""
    t: Minutes
    trigger: str
    decisions: tuple[DecisionRecord, ...]
    first_seq: int | None
    """Number of the first event emitted at the decision point; none when it emitted none."""
    last_seq: int | None
