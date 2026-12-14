"""A run as a worker holds it: taken in from its scenario or from a saved state, stepped, ended.

Every stop is handed over in one batch that says what the run said, what the
policy asked for there and how everything stands. The batches are held to what
the kernel says when it is run on its own: nothing is changed on the way.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from portev.contracts import Batch, ObservationReceiptRecord
from portev.dispatch import make
from portev.domain import Minutes
from portev.sim import (
    Action,
    Assign,
    FleetWorld,
    GiveUp,
    Observation,
    SimEngine,
    Stop,
    load_scenario,
)
from portev.sim.decisions import Candidate, DecisionContext
from portev.worker import protocol, session
from portev.worker.session import HeldRun, Refusal
from tests.support.fleet_run import Scripted, that_can_be_given
from tests.support.worker import POLICY, RUN, SEED, Ticks, a_held, the_events_of
from tests.support.yard import a_task, a_vehicle, yard

Said = tuple[int, float, str, str, dict[str, Any]]
ONE_LOOK_OF_THE_CLOCK_S = 0.5
AT_A_DECISION_POINT = "decision_point"


def batches_to_the_end(held: HeldRun) -> list[Batch]:
    """Step a held run to the end of its shift, a batch for every stop on the way."""
    batches = []
    while not held.finished:
        batches.append(held.batch_of_step("Q", held.step(None)))
    return batches


def the_rest_of(held: HeldRun) -> list[Said]:
    """What a held run says from where it stands to the end of the shift."""
    return [said for batch in batches_to_the_end(held) for said in the_events_of(batch)]


def a_run_two_decision_points_in(scenario: Mapping[str, Any]) -> tuple[HeldRun, list[Said], dict]:
    """A run two decision points in: the run, what it said so far, and the state it stands in."""
    held = a_held(scenario)
    said: list[Said] = []
    for _ in range(2):
        said.extend(the_events_of(held.batch_of_step("Q", held.step(None))))
    saved = dict(held.batch("Q", events=(), stop=AT_A_DECISION_POINT, final=False).state)
    return held, said, saved


def an_outage_of_the_first_charger(the_scenario: Mapping[str, Any]) -> dict[str, Any]:
    """The first charger of the scenario out of service from minute 10 for half an hour."""
    return {
        "event_id": "D-TEST",
        "event_type": "charger_outage",
        "start_min": 10.0,
        "duration_min": 30.0,
        "target_id": the_scenario["chargers"][0]["charger_id"],
        "magnitude": 1.0,
        "unit": "charger_count",
    }


ONE_VEHICLE = (a_vehicle("V1", "N1", 60.0),)
TWO_VEHICLES = (a_vehicle("V0", "N0", 60.0), a_vehicle("V1", "N1", 60.0))


def the_yard_in_the_worker(
    monkeypatch: pytest.MonkeyPatch, policy: Any, vehicles: Sequence[Any] = ONE_VEHICLE
) -> None:
    """Put the yard, a task and `vehicles`, where the worker reads a scenario and a policy from."""
    the_yard = yard((a_task("T0", "N0", "N3"),), vehicles=vehicles)
    monkeypatch.setattr(session, "load_scenario", lambda _: the_yard)
    monkeypatch.setattr(session, "make", lambda _: policy)


# --- what one batch says -----------------------------------------------------------------------


def test_a_run_taken_in_from_its_scenario_stands_at_the_start_of_the_shift(the_scenario) -> None:
    held = a_held(the_scenario)

    assert held.at_min == 0.0
    assert not held.started and not held.finished
    assert (held.policy, held.policy_version) == (POLICY, "1.0.0")


def test_the_first_step_is_handed_over_as_a_batch_that_ends_at_the_first_decision_point(
    the_scenario,
) -> None:
    held = a_held(the_scenario)

    batch = held.batch_of_step("Q1", held.step(None))

    assert (batch.kind, batch.request_id, batch.run_id) == ("batch", "Q1", RUN)
    assert (batch.stop, batch.decision_point, batch.final, batch.outcome) == (
        AT_A_DECISION_POINT,
        1,
        False,
        None,
    )
    assert batch.events[0].type == "run.started"
    assert [event.seq for event in batch.events] == list(range(1, len(batch.events) + 1))
    assert (batch.first_seq, batch.last_seq) == (1, len(batch.events))


def test_a_batch_says_what_the_policy_asked_for_at_the_decision_point(the_scenario) -> None:
    held = a_held(the_scenario)

    batch = held.batch_of_step("Q1", held.step(None))

    assert batch.decisions
    for record in batch.decisions:
        assert record.decision == 1 and record.trigger
        assert record.action.kind == "assign"
        assert record.action.vehicle_id and record.action.task_id and record.action.rationale
        assert record.t == 0.0
        assert record.compute_ms >= 0.0


def test_a_batch_says_how_every_vehicle_and_every_task_stands(the_scenario) -> None:
    held = a_held(the_scenario)

    batch = held.batch_of_step("Q1", held.step(None))

    # Every vehicle is handed over in the order of its name, with what it set out with.
    stood = sorted(the_scenario["vehicles"], key=lambda vehicle: vehicle["vehicle_id"])
    assert [vehicle.vehicle_id for vehicle in batch.vehicles] == [
        vehicle["vehicle_id"] for vehicle in stood
    ]
    assert [vehicle.soc_pct for vehicle in batch.vehicles] == pytest.approx(
        [vehicle["initial_soc_pct"] for vehicle in stood]
    )
    given = [task for task in batch.tasks if task.status == "assigned"]
    assert len(batch.tasks) == len(the_scenario["tasks"]) and given
    assert all(task.vehicle_id and task.plan_version == 1 for task in given)
    assert all(task.plan_version is None for task in batch.tasks if task.status != "assigned")
    # Chargers were kept for the vehicles that have to charge before they set out.
    chargers = {charger["charger_id"] for charger in the_scenario["chargers"]}
    assert batch.reservations
    assert all(
        reservation.charger_id in chargers
        and reservation.status == "active"
        and reservation.plan_version == 1
        and reservation.start_min < reservation.end_min
        for reservation in batch.reservations
    )


def test_a_batch_carries_the_state_of_the_run_as_plain_json(the_scenario) -> None:
    held = a_held(the_scenario)

    batch = held.batch_of_step("Q1", held.step(None))

    assert batch.state == held.engine.export_state()
    assert (batch.state["format"], batch.state["run_id"], batch.state["policy"]) == (
        "portev.sim-state.v1",
        RUN,
        POLICY,
    )
    assert json.loads(json.dumps(batch.state)) == batch.state


def test_a_batch_is_one_line_that_reads_back_as_it_was_written(the_scenario) -> None:
    held = a_held(the_scenario)
    batch = held.batch_of_step("Q1", held.step(None))

    line = protocol.line_of(batch)

    assert "\n" not in line
    assert protocol.reply_in(line) == batch


# --- the whole shift ---------------------------------------------------------------------------


def test_the_whole_shift_is_handed_over_in_batches_whose_events_run_on_without_a_gap(
    the_scenario,
) -> None:
    held = a_held(the_scenario)

    batches = batches_to_the_end(held)

    assert held.finished
    assert [batch.final for batch in batches] == [False] * (len(batches) - 1) + [True]
    last = batches[-1]
    assert (last.stop, last.outcome, last.sim_time_min) == ("shift_end", "completed", 480.0)
    numbers = [event.seq for batch in batches for event in batch.events]
    assert numbers == list(range(1, len(numbers) + 1))


def test_what_is_handed_over_is_what_the_kernel_says_when_it_runs_on_its_own(the_scenario) -> None:
    handed = the_rest_of(a_held(the_scenario))

    scenario = load_scenario(the_scenario)
    engine = SimEngine.load(scenario, FleetWorld(scenario), make(POLICY), run_id=RUN, seed=SEED)
    said = [*engine.step_to(Minutes(0.0)).events]
    while not engine.outcome:
        said.extend(engine.step_to().events)
    alone = [
        (
            event.seq,
            event.t,
            event.type,
            event.entity,
            json.loads(json.dumps(dict(event.payload))),
        )
        for event in said
    ]

    assert handed == alone


# --- taken up from a saved state ----------------------------------------------------------------


def test_a_run_taken_up_from_a_saved_state_goes_on_to_say_what_it_would_have_said(
    the_scenario,
) -> None:
    first, said_before, saved = a_run_two_decision_points_in(the_scenario)

    second = a_held(the_scenario, state=saved)

    assert second.at_min == first.at_min and not second.finished
    rest_of_second = the_rest_of(second)
    assert rest_of_second == the_rest_of(first)
    assert rest_of_second[0][0] == said_before[-1][0] + 1


def test_the_time_a_policy_took_is_read_off_the_clock_the_worker_was_given(the_scenario) -> None:
    held = a_held(the_scenario, clock=Ticks(step_s=ONE_LOOK_OF_THE_CLOCK_S))

    batch = held.batch_of_step("Q1", held.step(None))

    # Every look at this clock moves it half a second: one before the policy
    # is asked and one after it has answered, whatever it was asked for.
    assert {record.compute_ms for record in batch.decisions} == {500.0}


def test_a_decision_that_says_nothing_of_why_it_was_asked_for_is_not_handed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    the_yard_in_the_worker(monkeypatch, Scripted({1: (Assign("V1", "T0"),)}))
    held = a_held({})

    with pytest.raises(Refusal) as refused:
        held.batch_of_step("Q1", held.step(None))

    assert refused.value.code == "no_reason"
    assert "T0" in refused.value.message


def test_a_task_left_without_a_vehicle_is_asked_for_with_its_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    the_yard_in_the_worker(monkeypatch, Scripted({1: (GiveUp("T0", "no_feasible_vehicle"),)}))
    held = a_held({})

    batch = held.batch_of_step("Q1", held.step(None))

    (asked,) = batch.decisions
    assert asked.action.kind == "give_up"
    assert (asked.action.reason, asked.action.rationale) == ("no_feasible_vehicle",) * 2


def test_a_possibility_the_policy_looked_at_is_handed_over_even_when_it_says_nothing_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Looks:
        """Asks for the first vehicle, having looked at what the other would have done."""

        name = POLICY
        version = "0.0.0"

        def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
            if obs.moment.decision != 1 or not that_can_be_given(obs):
                return ()
            (task_id,) = that_can_be_given(obs)
            other = Assign("V0", task_id)
            ctx.consider(Candidate(other, ctx.preview(other), score=0.25))
            return (Assign("V1", task_id, rationale="the first that can"),)

    the_yard_in_the_worker(monkeypatch, Looks(), TWO_VEHICLES)
    held = a_held({})

    batch = held.batch_of_step("Q1", held.step(None))

    (asked,) = batch.decisions
    (looked_at,) = asked.candidates
    assert looked_at.action.vehicle_id == "V0" and looked_at.action.rationale == ""
    assert looked_at.score == 0.25
    assert looked_at.outcome is not None


# --- refused -----------------------------------------------------------------------------------


def test_a_policy_of_no_name_is_refused(the_scenario) -> None:
    with pytest.raises(Refusal) as refused:
        a_held(the_scenario, policy="no_such_policy")

    assert refused.value.code == "unknown_policy"
    assert "no_such_policy" in refused.value.message


def test_a_scenario_that_is_not_one_is_refused() -> None:
    with pytest.raises(Refusal) as refused:
        a_held({"scenario_id": "X"})

    assert refused.value.code == "bad_request"


def test_a_state_that_cannot_be_read_is_refused(the_scenario) -> None:
    with pytest.raises(Refusal) as refused:
        a_held(the_scenario, state={"format": "something-else"})

    assert refused.value.code == "bad_request"


def test_a_state_saved_of_another_run_is_refused(the_scenario) -> None:
    _, _, saved = a_run_two_decision_points_in(the_scenario)

    with pytest.raises(Refusal) as refused:
        a_held(the_scenario, state=saved, run_id="R-SOMEOTHER00001")

    assert refused.value.code == "bad_request"
    assert RUN in refused.value.message and "R-SOMEOTHER00001" in refused.value.message


def test_a_step_back_in_time_is_refused(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)

    with pytest.raises(Refusal) as refused:
        held.step(held.at_min - 1.0)

    assert refused.value.code == "failed"


def test_a_step_to_a_minute_ends_there_when_no_decision_point_lies_between(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)

    step = held.step(0.5)

    assert step.stop is Stop.TIME
    assert held.at_min == 0.5
    assert held.batch_of_step("Q2", step).stop == "time_reached"


def test_a_run_that_has_not_begun_takes_no_disturbance(the_scenario) -> None:
    with pytest.raises(Refusal) as refused:
        a_held(the_scenario).inject(an_outage_of_the_first_charger(the_scenario))

    assert refused.value.code == "cannot_inject"


def test_a_disturbance_that_cannot_be_made_is_refused(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)
    said = an_outage_of_the_first_charger(the_scenario)

    for broken in ({**said, "event_type": "no_such_thing"}, {"event_id": "D"}):
        with pytest.raises(Refusal) as refused:
            held.inject(broken)

        assert refused.value.code == "cannot_inject"


def test_a_disturbance_let_in_twice_is_refused(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)
    said = an_outage_of_the_first_charger(the_scenario)
    held.inject(said)

    with pytest.raises(Refusal) as refused:
        held.inject(said)

    assert refused.value.code == "cannot_inject"


def test_what_an_injection_says_is_said_at_once_as_plain_json(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)

    said = held.inject(an_outage_of_the_first_charger(the_scenario))

    (told,) = said
    assert (told.type, told.entity) == ("disturbance.injected", "D-TEST")
    batch = held.batch("Q3", events=said, stop="injected", final=True)
    assert batch.events[0].payload == {
        "disturbance_id": "D-TEST",
        "event_type": "charger_outage",
        "target_id": the_scenario["chargers"][0]["charger_id"],
        "magnitude": 1.0,
        "unit": "charger_count",
        "apply_at_min": 10.0,
    }


def test_a_run_that_has_not_begun_cannot_be_ended(the_scenario) -> None:
    with pytest.raises(Refusal) as refused:
        a_held(the_scenario).abort()

    assert refused.value.code == "run_ended"


def test_a_run_is_ended_where_it_stands_and_says_it_once(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)
    held.step(None)

    said = held.abort()

    assert [(event.type, event.entity) for event in said] == [("run.finished", RUN)]
    batch = held.batch("Q4", events=said, stop="cancelled", final=True)
    assert (batch.stop, batch.final, batch.outcome) == ("cancelled", True, "cancelled")
    assert held.finished


def test_a_run_that_ended_cannot_be_ended_again(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)
    held.abort()

    with pytest.raises(Refusal) as refused:
        held.abort()

    assert refused.value.code == "run_ended"


def test_timed_took_returns_zero_past_recorded_decisions() -> None:
    timed = session.Timed(make("fcfs_baseline"), Ticks())
    assert timed.took(0) == 0.0


def test_held_observe_records_receipts_and_refuses_invalid_payloads(the_scenario) -> None:
    held = a_held(the_scenario)
    held.step(None)
    veh = the_scenario["vehicles"][0]["vehicle_id"]
    charger = the_scenario["chargers"][0]["charger_id"]
    task = the_scenario["tasks"][0]["task_id"]

    # Bad observation payload raises CANNOT_OBSERVE.
    for bad in (
        {"event_id": "E1", "entity_type": "vehicle", "entity_id": veh, "field": "soc_pct"},
        {
            "source": " ",
            "event_id": "E1",
            "entity_type": "vehicle",
            "entity_id": veh,
            "field": "soc_pct",
        },
        {
            "source": "tel",
            "event_id": "E1",
            "entity_type": "vehicle",
            "entity_id": veh,
            "field": "soc_pct",
            "observed_at_min": True,
        },
        {
            "source": "tel",
            "event_id": "E1",
            "entity_type": "vehicle",
            "entity_id": "NOPE",
            "field": "soc_pct",
        },
    ):
        with pytest.raises(Refusal) as refused:
            held.observe(bad)
        assert refused.value.code == protocol.CANNOT_OBSERVE

    ev_q, rec_q = held.observe(
        {
            "source": "quality_case",
            "event_id": "Q-MISS",
            "entity_type": "vehicle",
            "entity_id": veh,
            "field": "initial_soc_pct",
            "value": None,
            "fault_type": "missing_soc",
            "case_id": "Q-MISS",
        }
    )
    assert rec_q.outcome == "quarantined"
    batch_q = held.batch(
        "Q-OBS-1", events=ev_q, stop=protocol.OBSERVED, final=True, receipts=(rec_q,)
    )
    assert len(batch_q.receipts) == 1 and batch_q.receipts[0].outcome == "quarantined"

    # Pre-built ObservationReceiptRecord passes through _receipt_of untouched.
    ev_dup, rec_dup = held.observe(
        {
            "source": "quality_case",
            "event_id": "Q-DUP",
            "entity_type": "task",
            "entity_id": task,
            "field": "task_id",
            "fault_type": "duplicate_task",
        }
    )
    prebuilt = ObservationReceiptRecord(
        source=rec_dup.source,
        event_id=rec_dup.event_id,
        entity_id=rec_dup.entity_id,
        field=rec_dup.field,
        outcome="duplicate",
        before_value=rec_dup.before_value,
        after_value=rec_dup.after_value,
    )
    batch_dup = held.batch(
        "Q-OBS-2", events=ev_dup, stop=protocol.OBSERVED, final=True, receipts=(prebuilt,)
    )
    assert batch_dup.receipts == [prebuilt]

    ev_st, rec_st = held.observe(
        {
            "source": "quality_case",
            "event_id": "Q-CH",
            "entity_type": "charger",
            "entity_id": charger,
            "field": "status",
            "value": "stale",
            "fault_type": "stale_charger_status",
        }
    )
    assert rec_st.outcome == "stale" and len(ev_st) == 2

    _, rec_ok = held.observe(
        {
            "source": "tel",
            "event_id": "Q-REC",
            "entity_type": "vehicle",
            "entity_id": veh,
            "field": "soc_pct",
            "value": float(the_scenario["vehicles"][0]["initial_soc_pct"]) + 1.0,
            "observed_at_min": 1.0,
            "sequence": 1,
        }
    )
    assert rec_ok.outcome == "applied"
