"""The engine: the clock, the queue of what is to come, and where the policy is asked.

The kernel knows time and order, and nothing of vehicles. What an action does
to the vehicles, the tasks and the chargers of a scenario is the world's
(``World``); what to ask for is the policy's (``Dispatcher``). Between them the
engine moves the clock from one event to the next, stops where a decision has
to be made, asks the policy there until it has asked for all it wants, and
numbers everything the run says.

A step ends at the next decision point, or at a minute named by the caller,
whichever comes first. The clock never goes back and never past the end of the
shift. The kernel reads no clock of the machine and writes nothing: how long a
decision took is for whoever calls it to measure, and the state it hands out
is plain JSON for the API to keep.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable

from portev.domain import Minutes
from portev.sim._json import field_of, mapping, number, text, whole
from portev.sim.actions import Action, Outcome
from portev.sim.decisions import Candidate, DecisionPoint, DecisionRecord, Dispatcher
from portev.sim.errors import (
    BrokenState,
    DecisionLoopRanAway,
    RunIsOver,
    SimError,
    TimeGoesBack,
)
from portev.sim.events import Event, EventDraft, EventQueue, on_the_clock
from portev.sim.observation import Moment, Observation, ObservationInput, ObservationOutcome
from portev.sim.scenario import Disturbance, SimScenario
from portev.sim.seeds import Seeds

STATE_FORMAT = "portev.sim-state.v1"
"""What ``export_state`` writes under ``format``. A state is read back only under this name."""

RUN_STARTED = "run.started"
RUN_FINISHED = "run.finished"

INITIAL = "initial"
"""The trigger of the first decision point of a run, before any event has made one."""

DEFAULT_TRIGGERS = frozenset({"task.released", "disturbance.applied", "disturbance.expired"})
"""The events after which the policy is asked, by their names in the event catalog."""

COMPLETED = "completed"
CANCELLED = "cancelled"
FAILED = "failed"
ENDINGS = (COMPLETED, CANCELLED, FAILED)

# How much a policy may ask for at one decision point: so much per task and
# per vehicle of the scenario, and a margin. It is a bound against a policy
# that never stops asking, not a bound on a plan, which cannot be longer than
# the tasks and the charges there is time for.
ACTIONS_PER_ENTITY = 8
ACTIONS_TO_SPARE = 16


class Stop(StrEnum):
    """Why a step ended."""

    DECISION = "decision_point"
    """The policy was asked at a decision point, and the step was told to stop there."""
    TIME = "time_reached"
    """The clock is at the minute the step was told to go to."""
    SHIFT_END = "shift_end"
    """The shift is over, and the run with it."""
    FINISHED = "finished"
    """The run was over already; nothing happened."""


class Line(Protocol):
    """How the world reaches the clock and the queue of the run."""

    @property
    def now(self) -> Minutes:
        """The minute the run is at."""
        ...

    def later(self, draft: EventDraft, order: int = 0, *, tag: str | None = None) -> None:
        """Put an event on the queue, at this minute or a later one."""
        ...

    def say(self, type: str, entity: str, payload: Mapping[str, object]) -> None:
        """Say that something happens at this very minute: it is said at once.

        Said while the world is told of an event, it is said after that event,
        so that the numbers of a minute tell what came of what.
        """
        ...

    def drop(self, tag: str) -> None:
        """Drop every event put on the queue under `tag` that has not happened yet."""
        ...

    def label(self) -> str:
        """A label no event has been given yet, for the events of one thing."""
        ...


class World(Protocol):
    """What the kernel leaves to the scenario: how actions and events change its entities.

    A world is plain data with methods, and nothing that cannot be saved: no
    thread, no lock, no connection. ``to_json`` and ``restore`` are how it is
    saved and read back, and what is saved has to be JSON.
    """

    def start(self, line: Line) -> None:
        """The run starts: put on the queue what the scenario has scheduled from the start."""
        ...

    def advance(self, event: EventDraft, line: Line) -> None:
        """An event is happening: the entity it is about changes accordingly.

        What the world says in being told is said at the minute of the event,
        after it.

        Raises ``IllegalTransition`` when the entity is not in a state from
        which it can; the run has then gone wrong, the event is not emitted,
        and nothing the world said in being told is either.
        """
        ...

    def finish(self, at_min: Minutes, line: Line) -> None:
        """The run ends at `at_min`: whatever was still under way is settled."""
        ...

    def observe(self, moment: Moment) -> Observation:
        """The run as it stands, for the policy."""
        ...

    def preview(self, action: Action) -> Outcome | None:
        """What would come of `action` if it were committed now. Nothing is changed.

        None for an action that has no plan, such as leaving a task without
        a vehicle; a ``Refused`` for one that cannot be done.
        """
        ...

    def commit(self, action: Action, line: Line) -> Outcome | None:
        """Do what `action` asks when it can be done, or say why it cannot.

        What cannot be done changes nothing. What can is planned whole the
        moment it is committed: the events it will give rise to go on the
        queue, and the vehicles and chargers are spoken for from then on.
        """
        ...

    def inject(self, disturbance: Disturbance, line: Line) -> None:
        """A disturbance is let into the run, to take effect at its minute."""
        ...

    def to_json(self) -> Mapping[str, object]:
        """The world as it stands, as JSON."""
        ...

    def restore(self, data: object) -> None:
        """Read back what ``to_json`` wrote. Raises ``BrokenState`` when it cannot be."""
        ...


@runtime_checkable
class ObservingWorld(Protocol):
    """Optional capability of a world that reconciles telemetry observations."""

    def observe_input(self, observation: ObservationInput, line: Line) -> ObservationOutcome: ...


@dataclass(slots=True)
class _Kernel:
    """What the engine itself keeps between two steps."""

    now: Minutes
    next_seq: int
    decision_points: int
    decisions: int
    labels: int
    queue: EventQueue
    seeds: Seeds
    finished: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "now": self.now,
            "next_seq": self.next_seq,
            "decision_points": self.decision_points,
            "decisions": self.decisions,
            "labels": self.labels,
            "queue": self.queue.to_json(),
            "seeds": self.seeds.to_json(),
            "finished": self.finished,
        }

    @classmethod
    def from_json(cls, data: object) -> _Kernel:
        saved = mapping(data, "the kernel of the run")

        def kept(name: str) -> object:
            return field_of(saved, name, "the kernel of the run")

        ended = kept("finished")
        if ended is not None and ended not in ENDINGS:
            raise BrokenState(f"the run is said to have ended as {ended!r}; it is one of {ENDINGS}")
        return cls(
            now=Minutes(number(kept("now"), "the minute of the run")),
            next_seq=whole(kept("next_seq"), "the number of the next event of the run"),
            decision_points=whole(
                kept("decision_points"), "the number of decision points of the run"
            ),
            decisions=whole(kept("decisions"), "the number of decisions of the run"),
            labels=whole(kept("labels"), "the number of labels of the run"),
            queue=EventQueue.from_json(kept("queue")),
            seeds=Seeds.from_json(kept("seeds")),
            finished=None if ended is None else text(ended, "how the run ended"),
        )


class _Channel:
    """The engine's side of ``Line``: what the world is given to reach the queue."""

    __slots__ = ("_engine",)

    def __init__(self, engine: SimEngine) -> None:
        self._engine = engine

    @property
    def now(self) -> Minutes:
        return self._engine._kernel.now

    def later(self, draft: EventDraft, order: int = 0, *, tag: str | None = None) -> None:
        engine = self._engine
        if on_the_clock(draft.t) < on_the_clock(engine._kernel.now):
            raise SimError(
                f"An event cannot be put at minute {draft.t}"
                f" when the run is at {engine._kernel.now}"
            )
        engine._kernel.queue.push(draft, order, tag=tag)

    def say(self, type: str, entity: str, payload: Mapping[str, object]) -> None:
        draft = EventDraft(self.now, type, entity, payload)
        holding = self._engine._holding
        if holding is None:
            self._engine._emit(draft)
        else:
            holding.append(draft)

    def drop(self, tag: str) -> None:
        self._engine._kernel.queue.cancel(tag)

    def label(self) -> str:
        self._engine._kernel.labels += 1
        return f"a{self._engine._kernel.labels}"


class _Asking:
    """The engine's side of ``DecisionContext``: what the policy is given at one decision point."""

    __slots__ = ("_engine", "_looked_at", "_moment")

    def __init__(self, engine: SimEngine, moment: Moment) -> None:
        self._engine = engine
        self._moment = moment
        self._looked_at: list[Candidate] = []

    @property
    def scenario(self) -> SimScenario:
        return self._engine._scenario

    @property
    def config(self) -> Mapping[str, object] | None:
        return self._engine._config

    def preview(self, action: Action) -> Outcome | None:
        return self._engine._world.preview(action)

    def consider(self, *candidates: Candidate) -> None:
        self._looked_at.extend(candidates)

    def rng(self, name: str) -> random.Random:
        return self._engine._kernel.seeds.stream(name)

    def take(self) -> tuple[Candidate, ...]:
        """What was looked at since the last action was asked for."""
        looked_at = tuple(self._looked_at)
        self._looked_at.clear()
        return looked_at


@dataclass(frozen=True, slots=True)
class StepResult:
    """What one step of the run came to."""

    stop: Stop
    now: Minutes
    events: tuple[Event, ...]
    """Everything the run said in the step, in order and numbered."""
    decisions: tuple[DecisionRecord, ...]
    decision_points: tuple[DecisionPoint, ...]
    outcome: str | None
    """How the run ended, when it has; none while it goes on."""

    @property
    def finished(self) -> bool:
        return self.outcome is not None


class SimEngine:
    """A run on a scenario: its clock, its queue, and the policy it asks.

    Made by ``load`` or ``resume``; an engine made directly is not started.
    """

    def __init__(
        self,
        scenario: SimScenario,
        world: World,
        dispatcher: Dispatcher,
        *,
        triggers: frozenset[str] = DEFAULT_TRIGGERS,
        max_actions: int | None = None,
    ) -> None:
        """`triggers` are the events after which the policy is asked.

        `max_actions` bounds what a policy may ask for at one decision point;
        left out, it is so much per task and per vehicle of the scenario.
        """
        self._scenario = scenario
        self._world = world
        self._dispatcher = dispatcher
        self._triggers = frozenset(triggers)
        self._max_actions = (
            max_actions
            if max_actions is not None
            else ACTIONS_PER_ENTITY * (len(scenario.tasks) + len(scenario.vehicles))
            + ACTIONS_TO_SPARE
        )
        self._run_id = ""
        self._seed = 0
        self._config: Mapping[str, object] | None = None
        self._kernel = _Kernel(Minutes(0.0), 1, 0, 0, 0, EventQueue(), Seeds(0), None)
        self._pending: list[Event] = []
        # What the world says while it is told of an event: held back until
        # the event has been said, so that it is numbered after it.
        self._holding: list[EventDraft] | None = None
        self._line = _Channel(self)

    @classmethod
    def load(
        cls,
        scenario: SimScenario,
        world: World,
        dispatcher: Dispatcher,
        *,
        run_id: str,
        seed: int,
        config: Mapping[str, object] | None = None,
        triggers: frozenset[str] = DEFAULT_TRIGGERS,
        max_actions: int | None = None,
    ) -> SimEngine:
        """A run ready to start: at minute 0, with nothing happened.

        Nothing is emitted here. The first step says that the run started, and
        goes on from there.
        """
        if not run_id:
            raise ValueError("A run has to have an identifier")
        engine = cls(scenario, world, dispatcher, triggers=triggers, max_actions=max_actions)
        engine._run_id = run_id
        engine._seed = seed
        engine._config = config
        engine._kernel.seeds = Seeds(seed)
        engine._line.later(
            EventDraft(
                Minutes(0.0),
                RUN_STARTED,
                run_id,
                _run_payload(run_id, Minutes(0.0), dispatcher.name, None),
            )
        )
        world.start(engine._line)
        return engine

    @classmethod
    def resume(
        cls,
        scenario: SimScenario,
        world: World,
        dispatcher: Dispatcher,
        state: object,
        *,
        triggers: frozenset[str] = DEFAULT_TRIGGERS,
        max_actions: int | None = None,
    ) -> SimEngine:
        """A run put back where ``export_state`` found it.

        `scenario` has to be the one the state was saved on, and `world` the
        kind of world that was in the run: the state is read into it.
        """
        saved = mapping(state, "the state of the run")

        def kept(name: str) -> object:
            return field_of(saved, name, "the state of the run")

        if kept("format") != STATE_FORMAT:
            raise BrokenState(
                f"the state was written as {saved.get('format')!r};"
                f" this kernel reads {STATE_FORMAT}"
            )
        saved_scenario = text(kept("scenario_id"), "the scenario of the run")
        if saved_scenario != scenario.scenario_id:
            raise BrokenState(
                f"the state was saved on scenario {saved_scenario},"
                f" and is read on {scenario.scenario_id}"
            )
        saved_policy = text(kept("policy"), "the policy of the run")
        if saved_policy != dispatcher.name:
            raise BrokenState(
                f"the state was saved under policy {saved_policy},"
                f" and is read under {dispatcher.name}"
            )
        config = kept("config")
        engine = cls(scenario, world, dispatcher, triggers=triggers, max_actions=max_actions)
        engine._run_id = text(kept("run_id"), "the identifier of the run")
        engine._seed = whole(kept("seed"), "the seed of the run")
        engine._config = None if config is None else mapping(config, "the configuration of the run")
        engine._kernel = _Kernel.from_json(kept("kernel"))
        world.restore(kept("world"))
        return engine

    @property
    def scenario(self) -> SimScenario:
        return self._scenario

    @property
    def world(self) -> World:
        return self._world

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def now(self) -> Minutes:
        return self._kernel.now

    @property
    def outcome(self) -> str | None:
        """How the run ended; none while it goes on."""
        return self._kernel.finished

    @property
    def started(self) -> bool:
        """Whether the run has said that it started. The first step says it.

        Until then nothing is let into the run and it is not ended, so that
        what a run says always begins with its start.
        """
        return self._kernel.next_seq > 1

    def step_to(
        self, t_min: Minutes | None = None, *, stop_at_decision_point: bool = True
    ) -> StepResult:
        """Move the clock forward.

        The clock goes to the minute of the next event, and on to the next,
        until it comes to a decision point. There the policy is asked. The step
        ends after that when `stop_at_decision_point` is set, and goes on
        otherwise. Either way it ends at `t_min`, and at the end of the shift,
        whichever comes first. A minute behind the clock is refused.

        What the run says is handed out with the step. When the step raises,
        what was said before is kept and comes out with what ends the run, so
        that the numbers of a run have no gap in them.
        """
        if self._kernel.finished is not None:
            return StepResult(
                Stop.FINISHED, self._kernel.now, tuple(self._take()), (), (), self._kernel.finished
            )

        end = on_the_clock(self._scenario.shift_length_min)
        limit = end if t_min is None else min(on_the_clock(t_min), end)
        if limit < on_the_clock(self._kernel.now):
            raise TimeGoesBack(
                f"The run is at minute {self._kernel.now} and cannot go back to {t_min}"
            )

        records: list[DecisionRecord] = []
        points: list[DecisionPoint] = []
        stop = Stop.SHIFT_END
        while True:
            entry = self._kernel.queue.peek()
            if entry is None:
                # Nothing is left to happen, so the shift is over for this run.
                self._kernel.now = self._scenario.shift_length_min
                self._end(COMPLETED)
                stop = Stop.SHIFT_END
                break
            if entry.t > limit:
                if limit == end:
                    self._kernel.now = self._scenario.shift_length_min
                    self._end(COMPLETED)
                    stop = Stop.SHIFT_END
                else:
                    self._kernel.now = Minutes(limit)
                    stop = Stop.TIME
                break
            at = entry.t
            self._kernel.now = Minutes(at)
            trigger: str | None = None
            while (entry := self._kernel.queue.peek()) is not None and entry.t == at:
                self._kernel.queue.pop()
                said: list[EventDraft] = []
                self._holding = said
                try:
                    self._world.advance(entry.draft, self._line)
                finally:
                    self._holding = None
                self._emit(entry.draft)
                for draft in said:
                    self._emit(draft)
                if entry.draft.type in self._triggers and trigger is None:
                    trigger = entry.draft.type
            if at == end:
                self._end(COMPLETED)
                stop = Stop.SHIFT_END
                break
            # The first decision point comes before any event has made one.
            cause = INITIAL if self._kernel.decision_points == 0 else trigger
            if cause is not None:
                points.append(self._decide(records, cause))
                if stop_at_decision_point:
                    stop = Stop.DECISION
                    break
        return StepResult(
            stop,
            self._kernel.now,
            tuple(self._take()),
            tuple(records),
            tuple(points),
            self._kernel.finished,
        )

    def inject(self, disturbance: Disturbance) -> tuple[Event, ...]:
        """Let a disturbance into the run.

        The world says at once that it was let in, and puts on the queue the
        minutes at which it takes effect and ends. What it says at once is
        returned; the rest comes with the steps.
        """
        self._require_started()
        if self._kernel.finished is not None:
            raise RunIsOver(f"The run {self._run_id} ended as {self._kernel.finished}")
        said = self._take()
        self._world.inject(disturbance, self._line)
        return tuple(said + self._take())

    def observe(
        self, observation: ObservationInput
    ) -> tuple[tuple[Event, ...], ObservationOutcome]:
        """Reconcile an incoming telemetry observation or data quality case against the world."""
        self._require_started()
        if self._kernel.finished is not None:
            raise RunIsOver(f"The run {self._run_id} ended as {self._kernel.finished}")
        if not isinstance(self._world, ObservingWorld):
            raise SimError("The world of this run does not support observation ingestion")
        said = self._take()
        outcome = self._world.observe_input(observation, self._line)
        return tuple(said + self._take()), outcome

    def abort(self, outcome: str) -> tuple[Event, ...]:
        """End the run where it stands: it was cancelled, or it failed.

        Whatever was still under way is settled, and what is still on the
        queue is dropped. What the run says in settling, and that it ended, is
        returned.
        """
        if outcome not in (CANCELLED, FAILED):
            raise ValueError(f"A run is aborted as {CANCELLED} or {FAILED}, not as {outcome}")
        self._require_started()
        if self._kernel.finished is not None:
            raise RunIsOver(f"The run {self._run_id} ended already, as {self._kernel.finished}")
        said = self._take()
        self._finish(outcome, self._kernel.now)
        return tuple(said + self._take())

    def _require_started(self) -> None:
        if not self.started:
            raise SimError(
                f"The run {self._run_id} has not started; step it once before"
                " anything is let into it or it is ended"
            )

    def export_state(self) -> dict[str, object]:
        """The whole state of the run, as plain JSON.

        It is what a snapshot keeps and what a run is resumed from. The
        scenario is not in it: a state is read back only on the scenario it
        was saved on.
        """
        return {
            "format": STATE_FORMAT,
            "run_id": self._run_id,
            "scenario_id": self._scenario.scenario_id,
            "seed": self._seed,
            "policy": self._dispatcher.name,
            "config": self._config,
            "kernel": self._kernel.to_json(),
            "world": self._world.to_json(),
        }

    # --- what a step is made of ----------------------------------------------------------------

    def _emit(self, draft: EventDraft) -> Event:
        """Number the event and hold it until it is handed out with what the run says next."""
        event = draft.happened(self._kernel.next_seq)
        self._kernel.next_seq += 1
        self._pending.append(event)
        return event

    def _take(self) -> list[Event]:
        """The events said since they were last handed out."""
        pending = self._pending
        self._pending = []
        return pending

    def _decide(self, records: list[DecisionRecord], trigger: str) -> DecisionPoint:
        """Ask the policy at a decision point until it asks for nothing more."""
        self._kernel.decision_points += 1
        moment = Moment(self._kernel.now, self._kernel.decision_points, trigger)
        asking = _Asking(self, moment)
        first_seq = self._kernel.next_seq
        asked: list[DecisionRecord] = []
        while True:
            actions: Sequence[Action] = self._dispatcher.decide(self._world.observe(moment), asking)
            if len(actions) == 0:
                break
            if len(asked) + len(actions) > self._max_actions:
                raise DecisionLoopRanAway(trigger, moment.now, self._max_actions)
            for action in actions:
                outcome = self._world.commit(action, self._line)
                self._kernel.decisions += 1
                asked.append(
                    DecisionRecord(
                        self._kernel.decisions,
                        moment.decision,
                        moment.now,
                        trigger,
                        action,
                        outcome,
                        asking.take(),
                    )
                )
        records.extend(asked)
        said = self._kernel.next_seq - first_seq
        return DecisionPoint(
            moment.decision,
            moment.now,
            trigger,
            tuple(asked),
            first_seq if said else None,
            first_seq + said - 1 if said else None,
        )

    def _end(self, outcome: str) -> None:
        """The shift is over: the run ends at its last minute."""
        self._finish(outcome, self._scenario.shift_length_min)

    def _finish(self, outcome: str, at_min: Minutes) -> None:
        self._world.finish(at_min, self._line)
        self._kernel.queue = EventQueue()
        self._line.say(
            RUN_FINISHED,
            self._run_id,
            _run_payload(self._run_id, at_min, self._dispatcher.name, outcome),
        )
        self._kernel.now = at_min
        self._kernel.finished = outcome


def _run_payload(
    run_id: str, at_min: Minutes, policy: str, outcome: str | None
) -> dict[str, object]:
    """What the run says of itself: where its clock is, under which policy, and how it ended."""
    payload: dict[str, object] = {
        "run_id": run_id,
        "sim_time_min": at_min,
        "speed": 1.0,
        "policy": policy,
    }
    if outcome is not None:
        payload["outcome"] = outcome
    return payload
