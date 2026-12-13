"""The state of a run: what is saved of it, how a run is taken up from it, and
what is said of a state that is not what the kernel saved.

Also here: that what the run says is what the event contract reads, one for
one. The events are what the API keeps and what a client is told, and the
contract is where the worker and the API meet.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from portev.contracts import parse_event
from portev.domain import Minutes
from portev.sim import STATE_FORMAT, SimEngine, SimScenario, Stop, TaskStatus
from portev.sim.errors import BrokenState
from tests.support.broken import MISSING, break_at
from tests.support.broken import Path as Where
from tests.support.toy_policies import ByLot, DoesNothing, GivesUp
from tests.support.toy_run import RUN, Run, an_outage, load, to_the_end, told, whole
from tests.support.toy_world import APPLIED, EXPIRED, INJECTED, UNASSIGNED, ToyWorld

ROOT = Path(__file__).resolve().parents[3]
LIMITS = (7.0, 10.0, 10.0, 33.0)
"""The minutes a run is stepped to before it is saved, in the tests of taking it up again."""


def the_scenario(request: pytest.FixtureRequest, which: str) -> SimScenario:
    return request.getfixturevalue(which)


def stepped_and_saved(toy: SimScenario) -> tuple[Run, dict[str, object]]:
    """A run stepped to minute 33 the long way, and its state after JSON has had it."""
    engine = load(toy, ByLot(), seed=11, config={"lookahead_min": 20})
    run = Run(engine)
    for limit in LIMITS:
        run.steps.append(engine.step_to(Minutes(limit), stop_at_decision_point=False))
    return run, json.loads(json.dumps(engine.export_state()))


# --- what the run says is what the contract reads --------------------------------------------


@pytest.mark.parametrize("which", ("toy", "s003"))
def test_every_event_the_run_says_is_an_event_of_the_contract(
    request: pytest.FixtureRequest, which: str
) -> None:
    events = whole(the_scenario(request, which), ByLot()).events

    assert len(events) > 20
    for event in events:
        read = parse_event(event.to_json())
        assert read.model_dump(exclude_unset=True) == event.to_json()


def test_what_is_said_of_a_disturbance_and_of_a_task_left_alone_is_of_the_contract_too(
    toy: SimScenario,
) -> None:
    engine = load(toy, GivesUp())
    engine.step_to()
    said = list(engine.inject(an_outage())) + to_the_end(engine).events
    types = {event.type for event in said}
    assert {INJECTED, APPLIED, EXPIRED, UNASSIGNED} <= types
    for event in said:
        read = parse_event(event.to_json())
        assert read.model_dump(exclude_unset=True) == event.to_json()


# --- what is saved ---------------------------------------------------------------------------


def test_the_state_of_a_run_is_json_and_says_whose_it_is(toy: SimScenario) -> None:
    state = load(toy, ByLot(), seed=5, config={"lookahead_min": 20}).export_state()

    assert set(state) == {
        "format",
        "run_id",
        "scenario_id",
        "seed",
        "policy",
        "config",
        "kernel",
        "world",
    }
    assert (state["format"], state["run_id"], state["scenario_id"]) == (STATE_FORMAT, RUN, "TOY")
    assert (state["seed"], state["policy"], state["config"]) == (
        5,
        "rolling_heuristic",
        {"lookahead_min": 20},
    )
    assert json.loads(json.dumps(state)) == state

    kernel = state["kernel"]
    assert isinstance(kernel, dict)
    assert set(kernel) == {
        "now",
        "next_seq",
        "decision_points",
        "decisions",
        "labels",
        "queue",
        "seeds",
        "finished",
    }
    assert [
        kernel[name] for name in ("now", "decision_points", "decisions", "labels", "finished")
    ] == [
        0.0,
        0,
        0,
        0,
        None,
    ]
    queue = kernel["queue"]
    assert isinstance(queue, dict) and isinstance(queue["entries"], list)
    assert len(queue["entries"]) == 7
    assert kernel["seeds"] == {"root": 5, "streams": []}


def test_a_run_started_with_no_configuration_says_so(toy: SimScenario) -> None:
    assert load(toy, ByLot()).export_state()["config"] is None


# --- taken up again --------------------------------------------------------------------------


def test_a_run_taken_up_from_its_saved_state_goes_on_as_it_would_have(
    toy: SimScenario,
) -> None:
    as_whole = whole(toy, ByLot(), seed=11, config={"lookahead_min": 20})
    first, state = stepped_and_saved(toy)

    again = SimEngine.resume(toy, ToyWorld(toy), ByLot(), state)
    assert (again.run_id, again.now, again.started, again.outcome) == (RUN, 33.0, True, None)
    assert again.scenario is toy

    rest = to_the_end(again)
    said = first.events + rest.events
    records = first.records + rest.records

    assert told(said) == told(as_whole.events)
    assert [record.to_json() for record in records] == [
        record.to_json() for record in as_whole.records
    ]
    saved = json.dumps(again.export_state(), sort_keys=True)
    assert saved == json.dumps(as_whole.engine.export_state(), sort_keys=True)


def test_a_state_saved_after_the_run_ended_is_read_as_a_run_that_is_over(
    toy: SimScenario,
) -> None:
    as_whole = whole(toy, ByLot())
    state = json.loads(json.dumps(as_whole.engine.export_state()))

    again = SimEngine.resume(toy, ToyWorld(toy), ByLot(), state)

    assert again.outcome == "completed" and again.now == 480.0
    assert again.step_to().stop is Stop.FINISHED


def test_a_state_is_read_only_on_the_scenario_and_under_the_policy_it_was_saved(
    toy: SimScenario, s003: SimScenario
) -> None:
    state = load(toy, ByLot()).export_state()

    with pytest.raises(BrokenState, match="saved on scenario TOY, and is read on S003"):
        SimEngine.resume(s003, ToyWorld(s003), ByLot(), state)
    with pytest.raises(
        BrokenState, match="saved under policy rolling_heuristic, and is read under fcfs_baseline"
    ):
        SimEngine.resume(toy, ToyWorld(toy), DoesNothing(), state)


# --- a state that is not what the kernel saved ------------------------------------------------

KERNEL = ("kernel",)
QUEUE = (*KERNEL, "queue")

# Where a saved state is broken, and what the kernel says of it: the place, by
# name. Each break is a path into the saved state, what is put there (`MISSING`
# takes what is there away), and what the kernel has to say.
BREAKS: dict[str, tuple[Where, object, str]] = {
    "there is no format": (
        ("format",),
        MISSING,
        "the state of the run has no format in the saved state",
    ),
    "the format is another": (
        ("format",),
        "portev.sim-state.v2",
        "the state was written as 'portev.sim-state.v2'; this kernel reads portev.sim-state.v1",
    ),
    "the format is nothing": (
        ("format",),
        None,
        "the state was written as None; this kernel reads portev.sim-state.v1",
    ),
    "there is no scenario": (
        ("scenario_id",),
        MISSING,
        "the state of the run has no scenario_id in the saved state",
    ),
    "the scenario is nothing": (
        ("scenario_id",),
        None,
        "the scenario of the run is None in the saved state; it has to be a text",
    ),
    "the state is of another scenario": (
        ("scenario_id",),
        "S009",
        "the state was saved on scenario S009, and is read on TOY",
    ),
    "there is no policy": (
        ("policy",),
        MISSING,
        "the state of the run has no policy in the saved state",
    ),
    "the policy is nothing": (
        ("policy",),
        "",
        "the policy of the run is '' in the saved state; it has to be a text",
    ),
    "the state is of another policy": (
        ("policy",),
        "fcfs_baseline",
        "the state was saved under policy fcfs_baseline, and is read under rolling_heuristic",
    ),
    "there is no run identifier": (
        ("run_id",),
        MISSING,
        "the state of the run has no run_id in the saved state",
    ),
    "the run identifier is nothing": (
        ("run_id",),
        "",
        "the identifier of the run is '' in the saved state; it has to be a text",
    ),
    "there is no seed": (("seed",), MISSING, "the state of the run has no seed in the saved state"),
    "the seed is not whole": (
        ("seed",),
        "5",
        "the seed of the run is '5' in the saved state; it has to be an integer",
    ),
    "the configuration is not an object": (
        ("config",),
        5,
        "the configuration of the run is 5 in the saved state; it has to be an object",
    ),
    "there is no configuration": (
        ("config",),
        MISSING,
        "the state of the run has no config in the saved state",
    ),
    "there is no kernel": (
        ("kernel",),
        MISSING,
        "the state of the run has no kernel in the saved state",
    ),
    "the kernel is not an object": (
        ("kernel",),
        5,
        "the kernel of the run is 5 in the saved state; it has to be an object",
    ),
    "the clock is not there": (
        (*KERNEL, "now"),
        MISSING,
        "the kernel of the run has no now in the saved state",
    ),
    "the clock is not a number": (
        (*KERNEL, "now"),
        "soon",
        "the minute of the run is 'soon' in the saved state; it has to be a finite number",
    ),
    "the number of the next event is not there": (
        (*KERNEL, "next_seq"),
        MISSING,
        "the kernel of the run has no next_seq in the saved state",
    ),
    "the number of the next event is not whole": (
        (*KERNEL, "next_seq"),
        3.0,
        "the number of the next event of the run is 3.0 in the saved state;"
        " it has to be an integer",
    ),
    "the number of decision points is a text": (
        (*KERNEL, "decision_points"),
        "1",
        "the number of decision points of the run is '1' in the saved state;"
        " it has to be an integer",
    ),
    "the number of decision points is not there": (
        (*KERNEL, "decision_points"),
        MISSING,
        "the kernel of the run has no decision_points in the saved state",
    ),
    "the number of decisions is not there": (
        (*KERNEL, "decisions"),
        MISSING,
        "the kernel of the run has no decisions in the saved state",
    ),
    "the number of labels is nothing": (
        (*KERNEL, "labels"),
        None,
        "the number of labels of the run is None in the saved state; it has to be an integer",
    ),
    "the number of labels is not there": (
        (*KERNEL, "labels"),
        MISSING,
        "the kernel of the run has no labels in the saved state",
    ),
    "the run is said to have ended otherwise": (
        (*KERNEL, "finished"),
        "over",
        "the run is said to have ended as 'over';"
        " it is one of ('completed', 'cancelled', 'failed')",
    ),
    "the outcome is not a text": (
        (*KERNEL, "finished"),
        3,
        "the run is said to have ended as 3; it is one of ('completed', 'cancelled', 'failed')",
    ),
    "it is not said whether the run ended": (
        (*KERNEL, "finished"),
        MISSING,
        "the kernel of the run has no finished in the saved state",
    ),
    "the queue is not there": (
        (*KERNEL, "queue"),
        MISSING,
        "the kernel of the run has no queue in the saved state",
    ),
    "the queue has no serial": (
        (*QUEUE, "serial"),
        MISSING,
        "the queue has no serial in the saved state",
    ),
    "the seeds are not there": (
        (*KERNEL, "seeds"),
        MISSING,
        "the kernel of the run has no seeds in the saved state",
    ),
    "the seeds have no root": (
        (*KERNEL, "seeds", "root"),
        MISSING,
        "the seeds has no root in the saved state",
    ),
    "there is no world": (
        ("world",),
        MISSING,
        "the state of the run has no world in the saved state",
    ),
    "the world is not an object": (
        ("world",),
        5,
        "the toy world is 5 in the saved state; it has to be an object",
    ),
}


def saved_state(toy: SimScenario) -> dict[str, object]:
    _, state = stepped_and_saved(toy)
    return state


@pytest.mark.parametrize("what", sorted(BREAKS))
def test_a_saved_state_that_is_not_what_was_saved_is_said_by_name(
    toy: SimScenario, what: str
) -> None:
    state = saved_state(toy)
    path, value, said = BREAKS[what]
    break_at(state, path, value)

    with pytest.raises(BrokenState) as caught:
        SimEngine.resume(toy, ToyWorld(toy), ByLot(), state)

    assert said in str(caught.value)


def test_a_state_that_is_not_an_object_is_not_read(toy: SimScenario) -> None:
    with pytest.raises(
        BrokenState, match="the state of the run is 7 in the saved state; it has to be an object"
    ):
        SimEngine.resume(toy, ToyWorld(toy), ByLot(), 7)


def test_a_state_that_cannot_be_read_leaves_the_world_it_is_read_with_alone(
    toy: SimScenario,
) -> None:
    state = saved_state(toy)
    break_at(state, (*KERNEL, "queue", "serial"), MISSING)
    world = ToyWorld(toy)

    with pytest.raises(BrokenState):
        SimEngine.resume(toy, world, ByLot(), state)

    assert world.tasks["T3"].status is TaskStatus.PENDING
    assert world.now == 0.0


def test_the_scenario_is_said_before_the_policy_and_the_policy_before_the_rest(
    toy: SimScenario,
) -> None:
    state = saved_state(toy)
    break_at(state, ("scenario_id",), "S009")
    break_at(state, ("policy",), "fcfs_baseline")
    break_at(state, ("run_id",), MISSING)

    with pytest.raises(BrokenState, match="saved on scenario S009"):
        SimEngine.resume(toy, ToyWorld(toy), ByLot(), state)
    break_at(state, ("scenario_id",), "TOY")
    with pytest.raises(BrokenState, match="saved under policy fcfs_baseline"):
        SimEngine.resume(toy, ToyWorld(toy), ByLot(), state)


def test_every_field_the_kernel_reads_of_a_saved_state_is_taken_away_below() -> None:
    """A field the kernel starts to read and no test takes away would be read
    without being looked at."""
    source = (ROOT / "libs" / "sim" / "src" / "portev" / "sim" / "engine.py").read_text(
        encoding="utf-8"
    )
    of_the_kernel, of_the_state = source.split("class _Channel", maxsplit=1)
    read_of_the_kernel = set(re.findall(r'kept\("([a-z_]+)"\)', of_the_kernel))
    read_of_the_state = set(re.findall(r'kept\("([a-z_]+)"\)', of_the_state))

    taken_away = {path for path, value, _ in BREAKS.values() if value is MISSING}
    assert {path[1] for path in taken_away if len(path) == 2} == read_of_the_kernel
    assert {path[0] for path in taken_away if len(path) == 1} == read_of_the_state
