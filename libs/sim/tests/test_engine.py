"""The engine: where the clock stops, what makes a decision point, how a run is
numbered, and what becomes of a policy or a world that misbehaves.

The world here is the toy world of ``tests/support/toy_world.py``: a task takes
ten minutes from the minute a vehicle is free to start it. What is under test
is the engine; the toy world only makes its behaviour visible.

What the kernel is accepted on is the first test: a run made twice from the
same seed says the same events, one by one. How a run is saved and taken up
again is in ``test_engine_state.py``.
"""

from __future__ import annotations

import json
import random

import pytest

from portev.contracts import EVENT_TYPES
from portev.domain import Kilometres, KilowattHours, Minutes, Percent
from portev.sim import (
    CANCELLED,
    DEFAULT_TRIGGERS,
    FAILED,
    INITIAL,
    Activity,
    Assign,
    Assignment,
    Candidate,
    ChargerStatus,
    Event,
    GiveUp,
    IllegalTransition,
    Refused,
    RunIsOver,
    SimEngine,
    SimError,
    SimScenario,
    StepResult,
    Stop,
    TaskStatus,
    derived,
)
from portev.sim.errors import DecisionLoopRanAway, TimeGoesBack
from tests.support.toy_policies import (
    AsksForWhatCannotBe,
    AsksTimes,
    BreaksDown,
    ByLot,
    DoesNothing,
    GivesUp,
    GivesUpTwice,
    InBatches,
    LooksAndStops,
    LooksAround,
    LooksThenGives,
    NeverStops,
    Parks,
    UsesTheContext,
    WritesDown,
    waiting_tasks,
)
from tests.support.toy_run import (
    GIVEN_TO,
    RUN,
    SAID,
    SEED,
    STARTED_RUN,
    an_outage,
    load,
    to_the_end,
    told,
    whole,
)
from tests.support.toy_world import (
    APPLIED,
    ASSIGNED,
    COMPLETED,
    EXPIRED,
    HALF_FULL,
    INJECTED,
    RELEASED,
    STARTED,
    UNASSIGNED,
    Quiet,
    ToyWorld,
    small_scenario,
)


def the_scenario(request: pytest.FixtureRequest, which: str) -> SimScenario:
    return request.getfixturevalue(which)


Point = tuple[int, float, str, int, int | None, int | None]


def where_it_stopped(step: StepResult) -> tuple[Stop, list[Point]]:
    """Why the step ended, and the decision points it came to: their number, minute,
    trigger, how much was asked there, and the numbers of the events said there."""
    return step.stop, [
        (p.index, p.t, p.trigger, len(p.decisions), p.first_seq, p.last_seq)
        for p in step.decision_points
    ]


# --- what a run says, and whether it says it again --------------------------------------------


@pytest.mark.parametrize("seed", (SEED, 1, 0))
def test_a_run_made_twice_from_the_same_seed_says_the_same_events_one_by_one(
    s003: SimScenario, seed: int
) -> None:
    """What the kernel is accepted on."""
    first = whole(s003, ByLot(), seed=seed)
    second = whole(s003, ByLot(), seed=seed)

    assert len(first.events) > 100
    assert [event.to_json() for event in first.events] == [
        event.to_json() for event in second.events
    ]
    assert [record.to_json() for record in first.records] == [
        record.to_json() for record in second.records
    ]
    saved = json.dumps(first.engine.export_state(), sort_keys=True)
    assert saved == json.dumps(second.engine.export_state(), sort_keys=True)


def test_a_run_from_another_seed_is_another_run(s003: SimScenario) -> None:
    first = [event.to_json() for event in whole(s003, ByLot(), seed=SEED).events]

    for other in (SEED + 1, 1, 0):
        again = [event.to_json() for event in whole(s003, ByLot(), seed=other).events]
        assert again != first


def test_the_same_run_stepped_in_any_sizes_says_the_same_events(toy: SimScenario) -> None:
    as_whole = whole(toy, ByLot(), seed=5)
    engine = load(toy, ByLot(), seed=5)
    said: list[Event] = []
    limits = (
        0.0,
        5.0,
        5.0,
        10.0,
        10.0,
        10.5,
        199.0,
        200.0,
        300.0,
        474.0,
        475.0,
        479.0,
        480.0,
        600.0,
    )

    for limit in limits:
        step = engine.step_to(Minutes(limit), stop_at_decision_point=False)
        said.extend(step.events)
        assert engine.now == min(limit, 480.0)

    assert told(said) == told(as_whole.events) == SAID
    assert engine.outcome == "completed"


def test_what_a_whole_run_says_and_where_its_steps_end(toy: SimScenario) -> None:
    run = whole(toy, ByLot(), seed=5)

    assert told(run.events) == SAID
    assert [step.stop for step in run.steps] == [Stop.DECISION] * 4 + [Stop.SHIFT_END]
    for event in run.events:
        if event.type in (ASSIGNED, STARTED, COMPLETED):
            assert event.payload["vehicle_id"] == GIVEN_TO[event.entity]
    assert run.events[0].payload == STARTED_RUN
    assert run.engine.outcome == "completed"


@pytest.mark.parametrize("which", ("toy", "s003"))
def test_every_event_is_numbered_from_one_and_the_clock_never_goes_back(
    request: pytest.FixtureRequest, which: str
) -> None:
    events = whole(the_scenario(request, which), ByLot()).events

    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert [event.t for event in events] == sorted(event.t for event in events)
    assert events[0].type == "run.started" and events[-1].type == "run.finished"
    assert events[-1].t == 480.0


# --- the first step, and what is given to the policy ------------------------------------------


def test_the_first_step_says_that_the_run_started_and_asks_the_policy_at_once(
    toy: SimScenario,
) -> None:
    policy = ByLot()
    world = ToyWorld(toy)
    engine = load(toy, policy, seed=5, world=world)

    assert engine.started is False and engine.now == 0.0 and engine.outcome is None
    assert engine.run_id == RUN and engine.scenario is toy and engine.world is world

    step = engine.step_to()

    assert step.stop is Stop.DECISION and step.now == 0.0
    assert not step.finished and step.outcome is None
    assert told(step.events) == SAID[:3]
    # Asked once for what it wants, and once more to hear that it wants nothing more.
    assert policy.asked == 2


def test_the_policy_is_asked_before_anything_and_whenever_a_task_is_released(
    toy: SimScenario,
) -> None:
    policy = WritesDown()
    run = whole(toy, policy)

    # T1 and T2 are released at one minute: that is one decision point, not two.
    # T5 is released after the shift: the policy is never asked of it.
    asked = [(1, 0.0, INITIAL), (2, 10.0, RELEASED), (3, 200.0, RELEASED), (4, 475.0, RELEASED)]
    assert [(point.index, point.t, point.trigger) for point in run.points] == asked
    assert [(o.moment.decision, o.moment.now, o.moment.trigger) for o in policy.shown] == asked


def test_the_policy_is_asked_again_at_the_same_decision_point_until_it_asks_for_nothing(
    toy: SimScenario,
) -> None:
    policy = LooksThenGives()
    run = whole(toy, policy, seed=5)
    point = run.points[1]
    # Shown twice at the first decision point (the second time nothing waits),
    # and then once before T1 is given and once after.
    first, second = policy.shown[2:4]

    assert point.t == 10.0 and len(point.decisions) == 2
    assert [view.task_id for view in waiting_tasks(first)] == ["T1", "T2"]
    assert [view.task_id for view in waiting_tasks(second)] == ["T2"]
    assert second.tasks["T1"].status is TaskStatus.ASSIGNED
    assert second.tasks["T1"].vehicle_id == "V0"


def test_only_the_events_named_as_triggers_make_a_decision_point(toy: SimScenario) -> None:
    run = whole(toy, DoesNothing(), triggers=frozenset())

    assert [(point.t, point.trigger) for point in run.points] == [(0.0, INITIAL)]
    # The three are events of the catalog; the first decision point is not one.
    assert frozenset({RELEASED, APPLIED, EXPIRED}) == DEFAULT_TRIGGERS
    assert set(EVENT_TYPES) >= DEFAULT_TRIGGERS
    assert INITIAL not in EVENT_TYPES


def test_what_is_kept_of_each_thing_the_policy_asked_for(toy: SimScenario) -> None:
    run = whole(toy, ByLot(), seed=5)

    assert [
        (r.seq, r.decision, r.t, r.trigger, r.task_id, r.vehicle_id, r.charger_id)
        for r in run.records
    ] == [
        (1, 1, 0.0, INITIAL, "T0", "V1", None),
        (2, 2, 10.0, RELEASED, "T1", "V1", None),
        (3, 2, 10.0, RELEASED, "T2", "V0", None),
        (4, 3, 200.0, RELEASED, "T3", "V0", None),
        (5, 4, 475.0, RELEASED, "T4", "V1", None),
    ]
    for record in run.records:
        vehicle_id, task_id = record.vehicle_id, record.task_id
        assert vehicle_id is not None and task_id is not None
        why = f"the lot fell on {vehicle_id}"
        assert record.action == Assign(vehicle_id, task_id, rationale=why)
        assert record.action_type == "assign" and record.rationale == why
        assert record.accepted
        plan = record.outcome
        assert isinstance(plan, Assignment)
        assert (plan.vehicle_id, plan.task_id, plan.charge) == (vehicle_id, task_id, None)
        assert plan.start_min >= record.t
    written = run.records[0].to_json()
    assert json.loads(json.dumps(written)) == written
    assert (written["seq"], written["decision"], written["t"], written["trigger"]) == (
        1,
        1,
        0.0,
        INITIAL,
    )


def test_a_decision_point_knows_the_events_it_said_by_their_numbers(toy: SimScenario) -> None:
    run = whole(toy, ByLot(), seed=5)

    assert [(point.first_seq, point.last_seq) for point in run.points] == [
        (3, 3),
        (8, 9),
        (15, 15),
        (19, 19),
    ]
    for point in run.points:
        first, last = point.first_seq, point.last_seq
        assert first is not None and last is not None
        said = run.events[first - 1 : last]
        assert len(said) == len(point.decisions)
        assert {event.type for event in said} == {ASSIGNED}
        assert all(event.t == point.t for event in said)


def test_a_decision_point_at_which_nothing_was_asked_said_nothing(toy: SimScenario) -> None:
    run = whole(toy, DoesNothing())

    assert [(point.decisions, point.first_seq, point.last_seq) for point in run.points] == [
        ((), None, None)
    ] * 4
    assert run.records == []


def test_what_a_policy_is_shown_is_the_run_as_it_stands_at_that_minute(
    toy: SimScenario,
) -> None:
    policy = LooksThenGives()
    whole(toy, policy, seed=5)
    shown = policy.shown[2]

    assert shown.now == 10.0 and shown.scenario_id == "TOY" and shown.shift == toy.shift
    assert shown.tasks["T0"].status is TaskStatus.COMPLETED
    assert shown.tasks["T0"].vehicle_id == "V0"
    assert shown.tasks["T5"].status is TaskStatus.PENDING
    assert [view.task_id for view in waiting_tasks(shown)] == ["T1", "T2"]
    assert sorted(shown.vehicles) == ["V0", "V1"]
    assert shown.vehicles["V1"].activity is Activity.IDLE
    assert shown.vehicles["V1"].when_free.available_from_min == 0.0
    assert shown.chargers["TOY-C01"].charger is toy.chargers["TOY-C01"]
    assert shown.chargers["TOY-C01"].status is ChargerStatus.AVAILABLE


def test_what_a_policy_is_shown_stays_as_it_was_shown(toy: SimScenario) -> None:
    policy = LooksThenGives()
    whole(toy, policy, seed=5)

    assert policy.shown[0].tasks["T0"].status is TaskStatus.RELEASED
    assert policy.shown[1].tasks["T0"].status is TaskStatus.ASSIGNED
    assert policy.shown[2].tasks["T0"].status is TaskStatus.COMPLETED


def test_a_policy_is_given_the_scenario_its_configuration_and_the_chance_of_the_run(
    toy: SimScenario,
) -> None:
    policy = UsesTheContext()
    whole(toy, policy, config={"lookahead_min": 20})

    assert policy.scenario is toy
    assert policy.config == {"lookahead_min": 20}
    assert policy.same_stream and policy.lot == random.Random(derived(SEED, "lot")).random()
    assert policy.lot != random.Random(derived(SEED, "solver")).random()

    bare = UsesTheContext()
    whole(toy, bare)
    assert bare.config is None


def test_asking_what_would_come_of_an_action_changes_nothing(toy: SimScenario) -> None:
    policy = LooksAround()
    world = ToyWorld(toy)
    run = whole(toy, policy, world=world)
    found = policy.found
    plan = found["plan"]

    assert isinstance(plan, Assignment)
    assert (plan.vehicle_id, plan.task_id, plan.start_min, plan.finish_min) == (
        "V0",
        "T0",
        0.0,
        10.0,
    )
    assert found["nothing"] is None
    assert found["refused"] == Refused("task T5 cannot be given to V0")
    assert found["task"] is found["task_after"] is TaskStatus.RELEASED
    assert world.tasks["T0"].status is TaskStatus.RELEASED
    assert world.vehicles["V0"].free_from_min == 0.0
    assert ASSIGNED not in [event.type for event in run.events]


def test_what_cannot_be_done_is_refused_written_down_and_changes_nothing(
    toy: SimScenario,
) -> None:
    policy = AsksForWhatCannotBe()
    run = whole(toy, policy)
    first = run.points[0].decisions

    assert [(r.seq, r.vehicle_id, r.task_id, r.accepted) for r in first] == [
        (1, "V9", "T9", False),
        (2, "V0", "T9", False),
        (3, "V0", "T0", True),
    ]
    assert first[0].outcome == Refused("task T9 cannot be given to V9")
    assert first[1].outcome == Refused("task T9 cannot be given to V0")
    assert isinstance(first[2].outcome, Assignment)
    assert policy.asked == 5
    assert [event.entity for event in run.events if event.type == ASSIGNED] == ["T0"]
    assert "T9" not in [event.entity for event in run.events]


def test_the_possibilities_a_policy_says_it_looked_at_are_kept_with_what_it_asks_for(
    toy: SimScenario,
) -> None:
    run = whole(toy, ByLot(), seed=5)

    for record in run.records:
        (looked_at,) = record.candidates
        other = looked_at.action
        assert isinstance(other, Assign)
        assert other.vehicle_id != record.vehicle_id and other.task_id == record.task_id
        assert other.rationale == "the lot did not fall on it"
        plan = looked_at.outcome
        assert isinstance(plan, Assignment) and plan.vehicle_id == other.vehicle_id
        assert looked_at.score is None


def test_what_was_looked_at_is_kept_with_the_next_thing_asked_for_and_only_then(
    toy: SimScenario,
) -> None:
    run = whole(toy, LooksAndStops(), seed=5)
    (record,) = run.records
    (kept,) = record.candidates
    looked = Assign("V0", "T0")
    plan = Assignment(
        "V0",
        "T0",
        None,
        Minutes(0.0),
        Minutes(0.0),
        Minutes(10.0),
        HALF_FULL,
        Percent(79.0),
        KilowattHours(1.0),
        Kilometres(0.5),
        True,
        Minutes(0.0),
    )

    assert record.action == Assign("V1", "T0") and len(run.points) == 4
    assert kept == Candidate(looked, plan, 1.0)
    assert record.to_json()["candidates"] == [
        {"action": looked.to_json(), "outcome": plan.to_json(), "score": 1.0}
    ]


# --- a policy that misbehaves ----------------------------------------------------------------


def test_a_policy_that_never_stops_asking_is_cut_off(toy: SimScenario) -> None:
    engine = load(toy, NeverStops())

    with pytest.raises(DecisionLoopRanAway) as caught:
        engine.step_to()

    assert (
        str(caught.value) == "The policy handed out more than 80 actions at the decision point"
        " of initial at minute 0.0"
    )
    assert (caught.value.trigger, caught.value.at_min, caught.value.limit) == (INITIAL, 0.0, 80)


def test_a_policy_may_ask_for_as_much_as_it_is_allowed_to_and_no_more(toy: SimScenario) -> None:
    assert len(whole(toy, AsksTimes(5), max_actions=5).records) == 5

    with pytest.raises(DecisionLoopRanAway) as caught:
        whole(toy, AsksTimes(6), max_actions=5)
    assert caught.value.limit == 5


def test_what_a_policy_asks_for_in_one_go_is_counted_as_a_whole_before_any_of_it_is_done(
    toy: SimScenario,
) -> None:
    world = ToyWorld(toy)
    engine = load(toy, InBatches(), seed=5, world=world, max_actions=5)

    with pytest.raises(DecisionLoopRanAway):
        engine.step_to()

    assert world.tasks["T0"].vehicle_id == "V0"
    said = engine.abort(FAILED)
    assert [(event.seq, event.type) for event in said] == [
        (1, "run.started"),
        (2, RELEASED),
        (3, ASSIGNED),
        (4, "run.finished"),
    ]


def test_a_policy_that_breaks_down_takes_the_run_down_only_when_the_caller_ends_it(
    toy: SimScenario,
) -> None:
    world = ToyWorld(toy)
    engine = load(toy, BreaksDown(), world=world)

    with pytest.raises(RuntimeError, match="broke down"):
        engine.step_to()

    assert engine.outcome is None and engine.started is True
    said = engine.abort(FAILED)
    assert told(said) == [
        (1, 0.0, "run.started", RUN),
        (2, 0.0, RELEASED, "T0"),
        (3, 0.0, "run.finished", RUN),
    ]
    assert said[-1].payload == STARTED_RUN | {"policy": "fcfs_baseline", "outcome": "failed"}
    assert engine.outcome == "failed" and engine.now == 0.0 and world.closed_at == 0.0
    assert engine.step_to().stop is Stop.FINISHED


def test_a_task_is_left_without_a_vehicle_when_the_policy_gives_it_up(
    toy: SimScenario,
) -> None:
    run = whole(toy, GivesUp())
    left = [event for event in run.events if event.type == UNASSIGNED]

    assert [(event.seq, event.t, event.entity) for event in left] == [
        (3, 0.0, "T0"),
        (6, 10.0, "T1"),
        (7, 10.0, "T2"),
        (9, 200.0, "T3"),
        (11, 475.0, "T4"),
    ]
    assert left[0].payload == {"task_id": "T0", "vehicle_id": None, "reason": "no_feasible_vehicle"}
    assert all(r.action_type == "give_up" and r.outcome is None and r.accepted for r in run.records)
    assert all(r.vehicle_id is None and r.charger_id is None for r in run.records)
    assert run.records[0].action == GiveUp("T0", "no vehicle can do it", "nothing was left")
    assert run.records[0].to_json() == {
        "seq": 1,
        "decision": 1,
        "t": 0.0,
        "trigger": INITIAL,
        "action": {
            "kind": "give_up",
            "task_id": "T0",
            "reason": "no vehicle can do it",
            "rationale": "nothing was left",
        },
        "outcome": None,
        "candidates": [],
    }
    assert len([event for event in run.events if event.type == RELEASED]) == 5


def test_giving_up_a_task_that_is_not_waiting_is_refused(toy: SimScenario) -> None:
    run = whole(toy, GivesUpTwice())
    first, second = run.points[0].decisions

    assert first.accepted
    assert second.outcome == Refused("task T0 is not waiting to be given")
    assert len([event for event in run.events if event.type == UNASSIGNED]) == 1


# --- the clock --------------------------------------------------------------------------------


def test_the_clock_stops_at_the_minute_it_is_told_even_between_two_events(
    toy: SimScenario,
) -> None:
    engine = load(toy, ByLot(), seed=5)
    step = engine.step_to(Minutes(5.0), stop_at_decision_point=False)
    assert told(step.events) == SAID[:4] and step.stop is Stop.TIME and step.now == 5.0
    assert len(step.decision_points) == 1 and len(step.decisions) == 1

    # A step ends at the decision point, before the rest of what is at that minute.
    step = engine.step_to(Minutes(10.0))
    assert told(step.events) == SAID[4:9] and step.stop is Stop.DECISION and step.now == 10.0

    step = engine.step_to(Minutes(10.0))
    assert told(step.events) == SAID[9:11] and step.stop is Stop.TIME and step.now == 10.0

    step = engine.step_to(Minutes(15.0), stop_at_decision_point=False)
    assert step.events == () and step.stop is Stop.TIME and step.now == 15.0


def test_a_step_goes_on_past_a_decision_point_when_it_is_told_to(toy: SimScenario) -> None:
    step = load(toy, ByLot(), seed=5).step_to(Minutes(20.0), stop_at_decision_point=False)

    assert told(step.events) == SAID[:13] and step.stop is Stop.TIME and step.now == 20.0
    assert [point.index for point in step.decision_points] == [1, 2]
    assert [record.seq for record in step.decisions] == [1, 2, 3]


def test_the_clock_does_not_go_back(toy: SimScenario) -> None:
    engine = load(toy, ByLot())

    with pytest.raises(TimeGoesBack) as caught:
        engine.step_to(Minutes(-1.0))
    assert str(caught.value) == "The run is at minute 0.0 and cannot go back to -1.0"
    assert engine.now == 0.0

    engine.step_to(Minutes(10.0), stop_at_decision_point=False)
    with pytest.raises(TimeGoesBack):
        engine.step_to(Minutes(9.0))
    assert engine.now == 10.0


def test_the_run_ends_with_the_shift_and_says_nothing_of_what_comes_after_it(
    toy: SimScenario,
) -> None:
    world = ToyWorld(toy)
    run = whole(toy, ByLot(), seed=5, world=world)
    last = run.steps[-1]

    assert last.stop is Stop.SHIFT_END and last.finished and last.outcome == "completed"
    assert last.now == 480.0 and run.engine.now == 480.0
    assert told(last.events) == SAID[19:]
    assert last.events[-1].payload == STARTED_RUN | {
        "sim_time_min": 480.0,
        "outcome": "completed",
    }
    assert world.closed_at == 480.0
    # T5 is released at 485 and T4 would be done at 485: neither is said.
    assert "T5" not in [event.entity for event in run.events]
    assert len([event for event in run.events if event.type == COMPLETED]) == 4


def test_a_step_told_to_go_past_the_shift_ends_with_the_shift(toy: SimScenario) -> None:
    step = load(toy, ByLot(), seed=5).step_to(Minutes(600.0), stop_at_decision_point=False)

    assert told(step.events) == SAID and step.stop is Stop.SHIFT_END and step.finished


def test_a_run_that_is_over_is_stepped_no_further(toy: SimScenario) -> None:
    run = whole(toy, ByLot())
    again = run.engine.step_to(Minutes(100.0))

    assert again.stop is Stop.FINISHED and again.events == () and again.now == 480.0
    assert again.outcome == "completed" and again.finished


def test_a_run_in_which_nothing_is_left_to_happen_ends_with_the_shift(
    toy: SimScenario,
) -> None:
    engine = load(toy, DoesNothing(), world=Quiet(toy))
    first = engine.step_to()

    assert told(first.events) == [(1, 0.0, "run.started", RUN)] and first.stop is Stop.DECISION
    last = engine.step_to()
    assert told(last.events) == [(2, 480.0, "run.finished", RUN)]
    assert last.stop is Stop.SHIFT_END and last.finished


# --- a world that cannot do what it is told ---------------------------------------------------


def test_an_event_the_world_cannot_make_happen_is_not_said_and_no_number_is_used_up(
    toy: SimScenario,
) -> None:
    world = ToyWorld(toy, fails_on=STARTED)
    engine = load(toy, ByLot(), seed=5, world=world)
    engine.step_to()

    with pytest.raises(IllegalTransition) as caught:
        engine.step_to()

    assert str(caught.value) == "task T0 breaks toy-refusal: at task.started"
    assert world.told == ["run.started", RELEASED]
    said = engine.abort(FAILED)
    assert told(said) == [(4, 0.0, "run.finished", RUN)]
    assert engine.outcome == "failed" and engine.now == 0.0


def test_the_world_cannot_put_an_event_at_a_minute_the_run_has_left(toy: SimScenario) -> None:
    engine = load(toy, ByLot(), world=ToyWorld(toy, puts_events_in_the_past=True))

    with pytest.raises(SimError) as caught:
        engine.step_to()

    assert str(caught.value) == "An event cannot be put at minute -1.0 when the run is at 0.0"


def test_a_run_has_to_have_an_identifier(toy: SimScenario) -> None:
    with pytest.raises(ValueError, match="A run has to have an identifier"):
        SimEngine.load(toy, ToyWorld(toy), ByLot(), run_id="", seed=SEED)


def test_whether_an_action_can_be_done_is_the_worlds_to_say_whatever_its_kind(
    toy: SimScenario,
) -> None:
    run = whole(toy, Parks())
    (record,) = run.records

    assert record.action_type == "park"
    assert (record.vehicle_id, record.task_id, record.charger_id) == ("V0", None, None)
    assert record.outcome == Refused("the toy world cannot park")
    assert not record.accepted
    assert record.to_json()["action"] == {
        "kind": "park",
        "vehicle_id": "V0",
        "rationale": "to stand aside for a while",
    }


def test_an_event_at_the_last_minute_of_the_shift_is_said_and_makes_no_decision_point() -> None:
    """A shift of 200 minutes, with a task released at its last minute."""
    short = small_scenario(Minutes(200.0))
    run = whole(short, DoesNothing())

    assert told(run.events)[-2:] == [(5, 200.0, RELEASED, "T3"), (6, 200.0, "run.finished", RUN)]
    assert run.steps[-1].stop is Stop.SHIFT_END and run.engine.outcome == "completed"
    assert [(point.t, point.trigger) for point in run.points] == [
        (0.0, INITIAL),
        (10.0, RELEASED),
    ]


# --- disturbances, and ending the run --------------------------------------------------------


def test_a_disturbance_is_let_into_the_run_and_makes_decision_points_when_it_takes_effect(
    toy: SimScenario,
) -> None:
    engine = load(toy, ByLot(), seed=5)
    engine.step_to()

    said = engine.inject(an_outage())

    assert told(said) == [(4, 0.0, INJECTED, "TOY-D01")]
    assert said[0].payload == {
        "disturbance_id": "TOY-D01",
        "event_type": "charger_outage",
        "target_id": "TOY-C01",
        "magnitude": 1.0,
        "unit": "charger_count",
        "apply_at_min": 5.0,
    }
    # Each step ends at the decision point the disturbance makes. Nothing waits
    # when the outage begins and ends: the policy is asked and asks for nothing.
    step = engine.step_to()
    assert told(step.events) == [(5, 0.0, STARTED, "T0"), (6, 5.0, APPLIED, "TOY-D01")]
    assert where_it_stopped(step) == (Stop.DECISION, [(2, 5.0, APPLIED, 0, None, None)])

    step = engine.step_to()
    assert told(step.events) == [(7, 8.0, EXPIRED, "TOY-D01")]
    assert where_it_stopped(step) == (Stop.DECISION, [(3, 8.0, EXPIRED, 0, None, None)])

    step = engine.step_to()
    assert told(step.events) == [
        (8, 10.0, RELEASED, "T1"),
        (9, 10.0, RELEASED, "T2"),
        (10, 10.0, COMPLETED, "T0"),
        (11, 10.0, ASSIGNED, "T1"),
        (12, 10.0, ASSIGNED, "T2"),
    ]
    assert where_it_stopped(step) == (Stop.DECISION, [(4, 10.0, RELEASED, 2, 11, 12)])


def test_what_is_let_into_the_run_may_be_dropped_before_it_takes_effect(
    toy: SimScenario,
) -> None:
    engine = load(toy, ByLot(), seed=5, world=ToyWorld(toy, drops_what_it_injects=True))
    assert told(engine.step_to().events) == SAID[:3]
    assert [event.type for event in engine.inject(an_outage())] == [INJECTED]

    run = to_the_end(engine)
    # What was let in took the number 4; all else is said as it would have been.
    assert told(run.events) == [(seq + 1, *rest) for seq, *rest in SAID[3:]]
    assert not {APPLIED, EXPIRED} & {event.type for event in run.events}


def test_a_disturbance_that_would_have_started_in_the_past_is_not_let_in(
    toy: SimScenario,
) -> None:
    engine = load(toy, ByLot())
    engine.step_to(Minutes(10.0), stop_at_decision_point=False)

    with pytest.raises(SimError) as caught:
        engine.inject(an_outage())
    assert str(caught.value) == "An event cannot be put at minute 5.0 when the run is at 10.0"


def test_nothing_is_let_into_a_run_before_it_has_started_or_after_it_has_ended(
    toy: SimScenario,
) -> None:
    engine = load(toy, ByLot())
    with pytest.raises(SimError, match="has not started"):
        engine.inject(an_outage())
    with pytest.raises(SimError, match="has not started"):
        engine.abort(CANCELLED)
    assert engine.outcome is None

    to_the_end(engine)
    with pytest.raises(RunIsOver, match="ended as completed"):
        engine.inject(an_outage())
    with pytest.raises(RunIsOver, match="ended already, as completed"):
        engine.abort(CANCELLED)


def test_a_run_is_ended_where_it_stands_when_it_is_cancelled(toy: SimScenario) -> None:
    world = ToyWorld(toy)
    engine = load(toy, ByLot(), seed=5, world=world)
    engine.step_to(Minutes(10.0), stop_at_decision_point=False)

    said = engine.abort(CANCELLED)

    assert told(said) == [(12, 10.0, "run.finished", RUN)]
    assert said[0].payload == STARTED_RUN | {"sim_time_min": 10.0, "outcome": "cancelled"}
    assert engine.outcome == "cancelled" and engine.now == 10.0 and world.closed_at == 10.0
    assert engine.step_to().stop is Stop.FINISHED


def test_a_run_is_ended_only_as_cancelled_or_as_failed(toy: SimScenario) -> None:
    engine = load(toy, ByLot())
    engine.step_to()

    with pytest.raises(
        ValueError, match="A run is aborted as cancelled or failed, not as completed"
    ):
        engine.abort("completed")
    assert engine.outcome is None
