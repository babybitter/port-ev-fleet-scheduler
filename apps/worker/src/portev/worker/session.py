"""A run taken into the worker, and what is handed over of it at each stop.

``HeldRun`` is one run as a worker process holds it: the engine of the kernel
on the scenario, under the policy the run names, started from the scenario or
taken up from a state a worker saved before. Every stop of the run is told of
in one batch: what it said, what the policy asked for there, how its vehicles,
tasks and chargers stand, and the state as the kernel saves it.

The kernel takes nothing from the machine, not the time of day. How long a
policy took over a decision is measured here, around the kernel, by a clock
the worker hands in.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from enum import Enum
from typing import Any, Literal, cast

from portev.contracts import (
    ActionRecord,
    Batch,
    CandidateRecord,
    DecisionRecord,
    EventEnvelope,
    ObservationReceiptRecord,
)
from portev.dispatch import Dispatcher, UnknownPolicy, make
from portev.domain import Minutes
from portev.sim import (
    CANCELLED,
    Action,
    Event,
    FleetWorld,
    ObservationInput,
    ObservationOutcome,
    SimEngine,
    SimError,
    SimScenario,
    StepResult,
    Stop,
    load_scenario,
)
from portev.sim.decisions import DecisionContext
from portev.sim.decisions import DecisionRecord as Decided
from portev.sim.errors import BrokenState
from portev.sim.observation import Observation
from portev.sim.scenario import Disturbance, DisturbanceType, DisturbanceUnit
from portev.worker import protocol
from portev.worker.projection import reservations_of, tasks_of, vehicles_of
from portev.worker.protocol import OutcomeName, RefusalCode, StopName


class Refusal(Exception):
    """The worker cannot do what was asked: by the code of the contract, and in words."""

    def __init__(self, code: RefusalCode, message: str) -> None:
        super().__init__(message)
        self.code: RefusalCode = code
        self.message = message


Clock = Callable[[], float]


class Timed:
    """A policy with the clock on it: how long each call that asked for something took.

    The kernel numbers the decisions of a run; this counts only the calls made
    through it, so that a worker that took a run up from a saved state, with
    the decisions before that behind it, still finds the time of each.
    """

    def __init__(self, inner: Dispatcher, clock: Clock) -> None:
        self._inner = inner
        self._clock = clock
        # Said as the policy itself says them: the kernel writes them into the
        # state it saves, and reads them back when a run is taken up.
        self.name = inner.name
        self.version = inner.version
        self._spent: list[tuple[float, int]] = []

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        began = self._clock()
        actions = self._inner.decide(obs, ctx)
        self._spent.append(((self._clock() - began) * 1000.0, len(actions)))
        return actions

    def took(self, asked_before: int) -> float:
        """Milliseconds the policy took over the decision that is `asked_before` actions in."""
        seen = 0
        for milliseconds, asked in self._spent:
            if asked_before < seen + asked:
                return milliseconds
            seen += asked
        return 0.0


class HeldRun:
    """One run as a worker holds it."""

    def __init__(
        self,
        *,
        run_id: str,
        scenario: Mapping[str, Any],
        policy: str,
        config: Mapping[str, Any] | None,
        seed: int,
        state: Mapping[str, Any] | None,
        clock: Clock,
    ) -> None:
        """Take the run in: started from `scenario`, or taken up from `state`.

        Raises ``Refusal`` for what cannot be: a policy of no name, a scenario
        that is not one, a state that cannot be read or is another run's.
        """
        self.run_id = run_id
        try:
            self.scenario: SimScenario = load_scenario(scenario)
        except ValueError as caught:
            raise Refusal(
                protocol.BAD_REQUEST, f"the scenario cannot be read: {caught}"
            ) from caught
        try:
            self._timed = Timed(make(policy), clock)
        except UnknownPolicy as caught:
            raise Refusal(protocol.UNKNOWN_POLICY, str(caught)) from caught
        self._asked = 0
        # Kept apart from the engine, which keeps its world as any world: the
        # vehicles, tasks and chargers are read off it after every stop.
        self.world = FleetWorld(self.scenario)
        try:
            if state is None:
                self.engine = SimEngine.load(
                    self.scenario,
                    self.world,
                    self._timed,
                    run_id=run_id,
                    seed=seed,
                    config=config,
                )
            else:
                self.engine = SimEngine.resume(self.scenario, self.world, self._timed, state)
        except BrokenState as caught:
            raise Refusal(protocol.BAD_REQUEST, f"the state cannot be read: {caught}") from caught
        if self.engine.run_id != run_id:
            raise Refusal(
                protocol.BAD_REQUEST,
                f"the state was saved of run {self.engine.run_id}, and not of {run_id}",
            )

    @property
    def policy(self) -> str:
        return self._timed.name

    @property
    def policy_version(self) -> str:
        return self._timed.version

    @property
    def finished(self) -> bool:
        return self.engine.outcome is not None

    @property
    def started(self) -> bool:
        return self.engine.started

    @property
    def at_min(self) -> float:
        return self.engine.now

    def step(self, to_min: float | None) -> StepResult:
        """Move the run forward: to its next decision point, to `to_min`, or to the shift's end."""
        try:
            return self.engine.step_to(None if to_min is None else Minutes(to_min))
        except SimError as caught:
            raise Refusal(protocol.FAILED, f"the run went wrong: {caught}") from caught

    def inject(self, disturbance: Mapping[str, Any]) -> list[Event]:
        """Let a disturbance into the run; what it says at once is returned."""
        try:
            return list(self.engine.inject(_disturbance(disturbance)))
        except (SimError, ValueError, TypeError, KeyError) as caught:
            raise Refusal(protocol.CANNOT_INJECT, str(caught)) from caught

    def observe(self, observation: Mapping[str, Any]) -> tuple[list[Event], ObservationOutcome]:
        """Feed an incoming observation or data-quality case into the run."""
        try:
            events, outcome = self.engine.observe(_observation(observation))
            return list(events), outcome
        except (SimError, ValueError, TypeError, KeyError) as caught:
            raise Refusal(protocol.CANNOT_OBSERVE, str(caught)) from caught

    def abort(self) -> list[Event]:
        """End the run where it stands: cancelled. What it says in settling is returned."""
        try:
            return list(self.engine.abort(CANCELLED))
        except SimError as caught:
            raise Refusal(protocol.RUN_ENDED, str(caught)) from caught

    def batch(
        self,
        request_id: str,
        *,
        events: Sequence[Event],
        stop: StopName,
        final: bool,
        decisions: Sequence[Decided] = (),
        decision_point: int | None = None,
        receipts: Sequence[ObservationOutcome | ObservationReceiptRecord] = (),
    ) -> Batch:
        """What is handed over of the run at a stop.

        Every decision has to say why it was asked for: a decision without a
        reason cannot be explained later, and none of the stop is handed over.
        """
        return Batch(
            kind=protocol.BATCH,
            request_id=request_id,
            run_id=self.run_id,
            final=final,
            stop=stop,
            decision_point=decision_point,
            sim_time_min=self.engine.now,
            outcome=cast(OutcomeName | None, self.engine.outcome),
            first_seq=events[0].seq if events else None,
            last_seq=events[-1].seq if events else None,
            events=[_envelope_of(event) for event in events],
            decisions=[self._decision_of(record) for record in decisions],
            vehicles=vehicles_of(self.world),
            tasks=tasks_of(self.world),
            reservations=reservations_of(self.world),
            receipts=[_receipt_of(item) for item in receipts],
            state=dict(self.engine.export_state()),
        )

    def batch_of_step(self, request_id: str, step: StepResult, *, end_here: bool = False) -> Batch:
        """The batch of one step: what the run said on the way, and asked for where it stopped.

        The last of a step where the run ended, or stopped for any reason but a
        decision point; and the last of the request too where `end_here` says
        the request asked for that decision point.
        """
        final = end_here or step.finished or step.stop is not Stop.DECISION
        return self.batch(
            request_id,
            events=step.events,
            stop=STOPS[step.stop],
            final=final,
            decisions=step.decisions,
            decision_point=step.decision_points[-1].index if step.decision_points else None,
        )

    def _decision_of(self, record: Decided) -> DecisionRecord:
        took_ms = self._timed.took(self._asked)
        self._asked += 1
        action = record.action
        rationale = action.rationale
        if not rationale:
            # A refusal of a task carries its reason; a policy may have put all it had to say there.
            rationale = getattr(action, "reason", "") or ""
        if not rationale:
            raise Refusal(
                protocol.NO_REASON,
                f"decision {record.seq} of run {self.run_id} asks for {action.kind} of"
                f" {action.task_id} and says nothing of why",
            )
        return DecisionRecord(
            seq=record.seq,
            decision=record.decision,
            t=record.t,
            trigger=record.trigger,
            action=_action_of(action, rationale),
            outcome=None if record.outcome is None else record.outcome.to_json(),
            candidates=[
                CandidateRecord(
                    action=_action_of(candidate.action, candidate.action.rationale),
                    outcome=None if candidate.outcome is None else candidate.outcome.to_json(),
                    score=candidate.score,
                )
                for candidate in record.candidates
            ],
            compute_ms=took_ms,
        )


STOPS: dict[Stop, StopName] = {
    Stop.DECISION: protocol.AT_A_DECISION_POINT,
    Stop.TIME: protocol.TIME_REACHED,
    Stop.SHIFT_END: protocol.SHIFT_END,
    Stop.FINISHED: protocol.SHIFT_END,
}
"""Why a step ended, as the contract says it."""


def _envelope_of(event: Event) -> EventEnvelope:
    # The payload is made plain: the kernel says some of its values as enums,
    # and what the API keeps, and tells a client, is JSON.
    return EventEnvelope(
        seq=event.seq,
        t=event.t,
        type=event.type,
        entity=event.entity,
        payload=_plain(event.payload),
    )


def _plain(value: object) -> Any:
    """A value of the kernel as JSON writes it: an enum by what it says, a sequence as a list."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _action_of(action: Action, rationale: str) -> ActionRecord:
    """An action as the contract writes it, with the fields of both kinds in one shape."""
    giving_up = action.kind == "give_up"
    return ActionRecord(
        kind=cast(Literal["assign", "give_up"], action.kind),
        task_id=action.task_id or "",
        vehicle_id=None if giving_up else action.vehicle_id,
        charger_id=None if giving_up else action.charger_id,
        charge_to_kwh=None if giving_up else getattr(action, "charge_to_kwh", None),
        reason=getattr(action, "reason", None) if giving_up else None,
        rationale=rationale,
    )


def _disturbance(said: Mapping[str, Any]) -> Disturbance:
    """A disturbance as the contract writes it, with its units and its names on."""
    return Disturbance(
        event_id=said["event_id"],
        event_type=DisturbanceType(said["event_type"]),
        start_min=Minutes(float(said["start_min"])),
        duration_min=Minutes(float(said["duration_min"])),
        target_id=said.get("target_id") or "",
        magnitude=float(said["magnitude"]),
        unit=DisturbanceUnit(said["unit"]),
    )


def _required_str(said: Mapping[str, Any], key: str) -> str:
    value = said[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"observation.{key} must be a non-empty string")
    return value.strip()


def _observation(said: Mapping[str, Any]) -> ObservationInput:
    """Validate and coerce an incoming worker observation payload."""
    observed_at_raw = said.get("observed_at_min", 0.0)
    sequence_raw = said.get("sequence", 0)
    if isinstance(observed_at_raw, bool) or isinstance(sequence_raw, bool):
        raise ValueError("observation timestamps and sequence must be numeric")
    observed_at_min = float(0.0 if observed_at_raw is None else observed_at_raw)
    sequence = int(0 if sequence_raw is None else sequence_raw)
    if observed_at_min < 0 or sequence < 0:
        raise ValueError("observation observed_at_min and sequence must be non-negative")
    return ObservationInput(
        source=_required_str(said, "source"),
        event_id=_required_str(said, "event_id"),
        entity_type=_required_str(said, "entity_type"),
        entity_id=_required_str(said, "entity_id"),
        field=_required_str(said, "field"),
        value=said.get("value"),
        observed_at_min=observed_at_min,
        sequence=sequence,
        fault_type=None if said.get("fault_type") is None else str(said["fault_type"]),
        case_id=None if said.get("case_id") is None else str(said["case_id"]),
        injected_value=(
            None if said.get("injected_value") is None else str(said["injected_value"])
        ),
    )


def _receipt_of(item: ObservationOutcome | ObservationReceiptRecord) -> ObservationReceiptRecord:
    """Convert a kernel observation outcome into the reply contract shape."""
    if isinstance(item, ObservationReceiptRecord):
        return item
    outcome = cast(Literal["applied", "duplicate", "stale", "quarantined"], item.outcome)
    return ObservationReceiptRecord(
        source=item.source,
        event_id=item.event_id,
        entity_id=item.entity_id,
        field=item.field,
        outcome=outcome,
        before_value=_plain(item.before_value),
        after_value=_plain(item.after_value),
    )
