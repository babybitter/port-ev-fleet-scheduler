"""The loop of the worker: a request in, what it asks for out.

The worker reads from one end and writes to another, whatever carries them;
here both are in memory. What is held to: it does what it is asked, in the
order it is asked; a cancellation read while a run is advanced takes effect at
the next decision point and no sooner; a time limit the same; at the limit of
batches not yet said kept it stops advancing until some are; a heartbeat goes
out while it waits; when an end is gone, or it is told to stop, it ends.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from itertools import pairwise
from types import SimpleNamespace
from typing import Any

import pytest

from portev.contracts import (
    Batch,
    BatchAck,
    CapabilitiesReply,
    Refused,
    RunCancel,
    RunInject,
    RunObserve,
    RunSnapshot,
    WorkerCapabilities,
)
from portev.dispatch import names
from portev.worker import protocol
from portev.worker.identity import MAX_UNACKNOWLEDGED
from tests.support.worker import (
    RUN,
    THE_END,
    Ends,
    Serving,
    Ticks,
    answered,
    kept,
    of_the_reply,
    said_kept,
    served,
    the_advance,
    the_load,
)

A_WHILE = 0.2
"""Longer than a worker that went on would have needed to write one more batch."""
A_MOMENT = 1e-9
"""A time limit that is past before the first step is taken."""
THE_FIRST_DECISION_POINT = 1


def an_outage(the_scenario: dict) -> dict:
    """The first charger of the scenario out of service from minute 5 for half an hour."""
    return {
        "event_id": "D-TEST",
        "event_type": "charger_outage",
        "start_min": 5.0,
        "duration_min": 30.0,
        "target_id": the_scenario["chargers"][0]["charger_id"],
        "magnitude": 1.0,
        "unit": "charger_count",
    }


# --- answered as asked -------------------------------------------------------------------------


def test_what_a_worker_can_do_is_answered_before_any_run_is_taken_in() -> None:
    (said,) = answered(WorkerCapabilities(request_id="Q1", op="worker.capabilities")).read_back()

    assert isinstance(said, CapabilitiesReply) and said.request_id == "Q1"
    assert [policy.name for policy in said.policies] == sorted(names())


def test_a_line_that_is_not_a_request_is_refused_and_the_worker_goes_on() -> None:
    asked = WorkerCapabilities(request_id="Q1", op="worker.capabilities")

    refused, said = answered("not a request at all", asked).read_back()

    assert isinstance(refused, Refused)
    assert (refused.code, refused.request_id, refused.run_id) == ("bad_request", None, None)
    assert isinstance(said, CapabilitiesReply)


def test_what_is_asked_of_a_run_before_one_is_taken_in_is_refused() -> None:
    (refused,) = answered(the_advance("Q2")).read_back()

    assert (refused.code, refused.run_id, refused.request_id) == ("not_loaded", None, "Q2")


def test_a_run_is_taken_in_and_advanced_to_its_next_decision_point(the_scenario) -> None:
    (batch,) = kept(answered(the_load(the_scenario), the_advance("Q2")).read_back())

    # Asked for no minute, the next decision point is where the request ends.
    assert (batch.request_id, batch.run_id, batch.stop, batch.final) == (
        "Q2",
        RUN,
        "decision_point",
        True,
    )


def test_a_run_is_advanced_to_a_minute_in_one_request_and_a_batch_for_every_decision_point(
    the_scenario,
) -> None:
    batches = kept(answered(the_load(the_scenario), the_advance("Q2", to_min=30.0)).read_back())

    assert len(batches) > 2 and {batch.request_id for batch in batches} == {"Q2"}
    assert [batch.final for batch in batches] == [False] * (len(batches) - 1) + [True]
    assert all(batch.stop == "decision_point" for batch in batches[:-1])
    assert (batches[-1].stop, batches[-1].sim_time_min) == ("time_reached", 30.0)
    numbers = [event.seq for batch in batches for event in batch.events]
    assert numbers == list(range(1, len(numbers) + 1))


def test_a_run_is_advanced_to_the_end_of_its_shift(the_scenario) -> None:
    last = kept(answered(the_load(the_scenario), the_advance("Q2", to_min=480.0)).read_back())[-1]

    assert (last.final, last.stop, last.outcome, last.sim_time_min) == (
        True,
        "shift_end",
        "completed",
        480.0,
    )


def test_a_run_is_taken_up_from_a_state_and_goes_on_from_there(the_scenario) -> None:
    first = kept(answered(the_load(the_scenario), the_advance("Q2")).read_back())[0]

    taken_up = the_load(the_scenario, state=first.state, request_id="L2")
    (second, *_) = kept(answered(taken_up, the_advance("Q3")).read_back())

    assert first.last_seq is not None
    assert second.events[0].seq == first.last_seq + 1


def test_another_run_is_refused_while_one_is_held(the_scenario) -> None:
    other = the_load(the_scenario, request_id="L2", run_id="R-ANOTHER000001")

    (refused,) = answered(the_load(the_scenario), other).read_back()

    assert (refused.code, refused.request_id) == ("bad_request", "L2")
    assert "R-ANOTHER000001" in refused.message


def test_a_run_that_has_ended_is_refused_any_further_step(the_scenario) -> None:
    replies = answered(
        the_load(the_scenario),
        the_advance("Q2"),
        RunCancel(request_id="Q3", op="run.cancel"),
        the_advance("Q4"),
    ).read_back()

    first, ended, refused = replies
    assert first.request_id == "Q2" and first.final
    assert (ended.request_id, ended.final, ended.stop, ended.outcome) == (
        "Q3",
        True,
        "cancelled",
        "cancelled",
    )
    assert (refused.code, refused.request_id) == ("run_ended", "Q4")


def test_a_request_to_cancel_a_run_that_has_not_begun_is_refused(the_scenario) -> None:
    (refused,) = answered(
        the_load(the_scenario), RunCancel(request_id="Q2", op="run.cancel")
    ).read_back()

    assert refused.code == "bad_request" and "has not begun" in refused.message


def test_a_snapshot_of_a_run_is_one_final_batch_that_says_nothing(the_scenario) -> None:
    snap_request = RunSnapshot(request_id="Q3", op="run.snapshot")

    first, snap = kept(
        answered(the_load(the_scenario), the_advance("Q2"), snap_request).read_back()
    )

    assert (snap.request_id, snap.final, snap.stop, snap.events, snap.decisions) == (
        "Q3",
        True,
        "decision_point",
        [],
        [],
    )
    assert (snap.sim_time_min, snap.state, snap.vehicles) == (
        first.sim_time_min,
        first.state,
        first.vehicles,
    )


def test_an_injection_is_answered_with_what_it_said_at_once(the_scenario) -> None:
    let_in = RunInject(request_id="Q3", op="run.inject", disturbance=an_outage(the_scenario))

    _, told = kept(answered(the_load(the_scenario), the_advance("Q2"), let_in).read_back())

    assert (told.request_id, told.final, told.stop) == ("Q3", True, "injected")
    assert [(event.type, event.entity) for event in told.events] == [
        ("disturbance.injected", "D-TEST")
    ]


def test_an_injection_that_cannot_be_made_is_refused(the_scenario) -> None:
    let_in = RunInject(request_id="Q3", op="run.inject", disturbance=an_outage(the_scenario))

    (refused,) = answered(the_load(the_scenario), let_in).read_back()

    assert (refused.code, refused.request_id) == ("cannot_inject", "Q3")


# --- read between two steps of an advance -------------------------------------------------------


def advanced_with(
    the_scenario: dict, put_once_the_first_batch_is_written: Callable[[Ends, Batch], None]
) -> Ends:
    """A run advanced to minute 10, with a request put in as soon as the first batch is written."""
    ends = Ends(ignoring={THE_END.request_id})
    put = {"done": False}

    def on_write(line: str) -> None:
        reply = of_the_reply(line)
        if isinstance(reply, Batch) and not reply.final and not put["done"]:
            put["done"] = True
            put_once_the_first_batch_is_written(ends, reply)

    ends.on_write = on_write
    for request in (the_load(the_scenario), the_advance("Q2", to_min=10.0), THE_END):
        ends.send(request)
    served(ends)
    return ends


def test_a_cancellation_read_while_the_run_is_advanced_ends_it_at_the_next_decision_point(
    the_scenario,
) -> None:
    def cancel(ends: Ends, _: Batch) -> None:
        ends.send(RunCancel(request_id="Q9", op="run.cancel"))

    first, ended, told = kept(advanced_with(the_scenario, cancel).read_back())

    # The worker has just handed over one decision point when it reads the
    # request to cancel. The advance ends there, told so with nothing more said...
    assert (first.request_id, first.final, first.decision_point) == (
        "Q2",
        False,
        THE_FIRST_DECISION_POINT,
    )
    assert (ended.request_id, ended.final, ended.stop, ended.events) == (
        "Q2",
        True,
        "cancelled",
        [],
    )
    # ...and what the run said in settling is the answer to the request to cancel.
    assert (told.request_id, told.final, told.stop, told.outcome) == (
        "Q9",
        True,
        "cancelled",
        "cancelled",
    )
    assert [event.type for event in told.events] == ["run.finished"]


def test_an_injection_read_between_two_steps_is_answered_between_them(the_scenario) -> None:
    def inject(ends: Ends, _: Batch) -> None:
        ends.send(RunInject(request_id="Q5", op="run.inject", disturbance=an_outage(the_scenario)))

    batches = kept(advanced_with(the_scenario, inject).read_back())

    assert [batch.request_id for batch in batches[:2]] == ["Q2", "Q5"]
    assert (batches[1].final, batches[1].stop) == (True, "injected")
    assert batches[-1].final and batches[-1].request_id == "Q2"
    numbers = [event.seq for batch in batches for event in batch.events]
    assert numbers == list(range(1, len(numbers) + 1))


def test_a_request_read_while_an_advance_is_at_it_waits_its_turn_and_is_answered_after(
    the_scenario,
) -> None:
    def ask_again(ends: Ends, _: Batch) -> None:
        ends.send(the_advance("Q7", to_min=15.0))

    replies = advanced_with(the_scenario, ask_again).read_back()

    assert not [one for one in replies if isinstance(one, Refused)]
    last = kept(replies)[-1]
    assert (last.request_id, last.final, last.stop, last.sim_time_min) == (
        "Q7",
        True,
        "time_reached",
        15.0,
    )


def test_told_to_shut_down_while_a_run_is_advanced_the_advance_is_finished_and_then_it_ends(
    the_scenario,
) -> None:
    ends = Ends(ignoring={THE_END.request_id}, keeps_up=True)
    for request in (the_load(the_scenario), the_advance("Q2", to_min=10.0), THE_END):
        ends.send(request)

    served(ends)

    # The request to shut down was read between two steps of the advance, and
    # the advance was finished before the worker ended.
    last = kept(ends.read_back())[-1]
    assert (last.request_id, last.final, last.stop, last.sim_time_min) == (
        "Q2",
        True,
        "time_reached",
        10.0,
    )


# --- the time limit -----------------------------------------------------------------------------


def test_a_time_limit_ends_an_advance_at_the_next_decision_point(the_scenario) -> None:
    advance = the_advance("Q2", to_min=10.0, time_limit_s=1.0)

    first, ended = kept(
        answered(the_load(the_scenario), advance, clock=Ticks(step_s=0.6)).read_back()
    )

    # 0.6 of a second passes at every look at this clock, and the limit is of
    # one second: a step is taken, and only then is the limit found to be past.
    assert (first.stop, first.final) == ("decision_point", False)
    assert (ended.final, ended.stop, ended.events, ended.outcome) == (True, "timeout", [], None)


def test_a_time_limit_that_is_past_before_the_first_step_ends_the_advance_there(
    the_scenario,
) -> None:
    advance = the_advance("Q2", to_min=10.0, time_limit_s=A_MOMENT)

    # A second passes at every look at this clock: the limit of a moment is past at the first look.
    (ended,) = kept(answered(the_load(the_scenario), advance, clock=Ticks(step_s=1.0)).read_back())

    assert (ended.final, ended.stop, ended.events) == (True, "timeout", [])


# --- batches handed over and not said kept ------------------------------------------------------


def advance_while_the_api_keeps_nothing(
    the_scenario: dict, limit: int | None
) -> tuple[Ends, Serving, list[Any]]:
    """Start a run advancing to minute 30 while the API says nothing kept.

    The limit of batches not said kept is the one given, or the worker's own.
    """
    ends = Ends()
    serving = Serving(ends, **({} if limit is None else {"max_unacknowledged": limit}))
    serving.start()
    for request in (the_load(the_scenario), the_advance("Q2", to_min=30.0)):
        ends.send(request)
    at_the_limit = serving.worker.max_unacknowledged
    return ends, serving, ends.wait_for(at_the_limit)


def test_at_the_limit_of_batches_not_said_kept_the_worker_stops_advancing(the_scenario) -> None:
    ends, serving, handed = advance_while_the_api_keeps_nothing(the_scenario, limit=3)
    with serving:
        time.sleep(A_WHILE)

        assert len(handed) == 3 and kept(ends.read_back()) == handed
        assert serving.worker.unacknowledged == 3


def test_the_limit_of_the_worker_itself_is_eight_batches(the_scenario) -> None:
    ends, serving, handed = advance_while_the_api_keeps_nothing(the_scenario, limit=None)
    with serving:
        time.sleep(A_WHILE)

        assert len(handed) == MAX_UNACKNOWLEDGED == 8
        assert kept(ends.read_back()) == handed and serving.worker.unacknowledged == 8


def test_once_some_batches_are_said_kept_the_worker_goes_on_until_the_limit_is_reached_again(
    the_scenario,
) -> None:
    ends, serving, first = advance_while_the_api_keeps_nothing(the_scenario, limit=3)
    with serving:
        said_kept(ends, first[1].last_seq)
        later = kept(ends.wait_for(5))
        time.sleep(A_WHILE)

        # Two were said kept, so two more were handed over: the limit is reached again.
        assert len(later) == 5 and kept(ends.read_back()) == later
        assert serving.worker.unacknowledged == 3


def test_a_batch_said_kept_is_never_handed_over_again_and_what_follows_runs_on_from_it(
    the_scenario,
) -> None:
    ends, serving, first = advance_while_the_api_keeps_nothing(the_scenario, limit=3)
    with serving:
        said_kept(ends, first[1].last_seq)
        later = kept(ends.wait_for(5))

        # The three handed over first are the first three still, in their order...
        assert later[:3] == first
        # ...and what came after them was said on from where they ended.
        assert later[3].first_seq == first[2].last_seq + 1


def test_with_every_batch_said_kept_as_it_comes_the_advance_ends_as_it_was_asked(
    the_scenario,
) -> None:
    ends = Ends(keeps_up=True)
    with Serving(ends, max_unacknowledged=3):
        for request in (the_load(the_scenario), the_advance("Q2", to_min=30.0)):
            ends.send(request)

        last = kept(ends.wait_for_the_end())[-1]

    assert (last.final, last.stop, last.sim_time_min) == (True, "time_reached", 30.0)


# --- the heartbeat, the ends, the stop ----------------------------------------------------------


def test_a_heartbeat_goes_out_every_so_often_while_the_worker_waits_and_names_the_clock() -> None:
    ends = Ends()
    every = 0.05

    with Serving(ends, heartbeat_s=every, tick_s=0.01, clock=Ticks(step_s=0.5)):
        time.sleep(0.35)

    at = ends.said_at()
    beats = ends.read_all()
    # Not one beat more often than it was asked for (the clock of a machine
    # only moves in ticks, so a little early is allowed), and not one the less.
    assert 4 <= len(beats) <= 8
    assert all(later - sooner >= every * 0.7 for sooner, later in pairwise(at))
    # Every beat looks at the clock once, and every look moves it half a second.
    assert [beat.at_ms for beat in beats] == [
        1_000_000 + 500 * number for number in range(len(beats))
    ]


def test_when_the_end_read_from_is_gone_the_worker_ends(the_scenario) -> None:
    ends = Ends()
    ends.read_gone = True
    ends.send(the_load(the_scenario))

    served(ends)

    assert ends.written() == []


def test_when_the_end_written_to_is_gone_the_worker_ends(the_scenario) -> None:
    ends = Ends()
    ends.write_gone = True
    for request in (the_load(the_scenario), the_advance("Q2")):
        ends.send(request)

    served(ends)

    assert not ends.read_gone and ends.written() == []


def test_told_to_stop_between_two_steps_the_worker_ends_and_the_request_is_left_unanswered(
    the_scenario,
) -> None:
    written: list[str] = []
    ends = Ends(on_write=written.append, ignoring={THE_END.request_id})
    for request in (the_load(the_scenario), the_advance("Q2", to_min=30.0), THE_END):
        ends.send(request)

    served(ends, stopping=lambda: bool(written))

    batches = kept(ends.read_back())
    assert len(batches) == 1 and not batches[0].final


def test_told_to_stop_while_it_waits_the_worker_ends() -> None:
    ends = Ends()

    with Serving(ends) as worker:
        assert worker.worker.holding is None
        worker.stop()

    assert ends.written() == []


def test_heartbeat_ends_when_output_is_gone() -> None:
    ends = Ends()
    ends.write_gone = True
    with Serving(ends, heartbeat_s=0.02, tick_s=0.01):
        time.sleep(0.08)

    assert ends.written() == []


def test_top_level_ack_unknown_op_and_refused_load_keep_held_run(
    the_scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    ends = Ends(keeps_up=True)
    with Serving(ends) as serving:
        ends.send(the_load(the_scenario))
        ends.send(BatchAck(request_id="A0", op="batch.ack", through_seq=1))
        ends.send(the_load(the_scenario, policy="no_such_policy"))
        ends.send(RunSnapshot(request_id="Q3", op="run.snapshot"))
        replies = ends.wait_for(2)
        assert serving.worker.holding == RUN

    assert isinstance(replies[0], Refused) and replies[0].code == "unknown_policy"
    assert isinstance(replies[1], Batch) and replies[1].stop == "decision_point"

    # Defensive unknown-op branch when a parsed request carries an unknown op.
    fake_ends = Ends()
    fake_ends.send(WorkerCapabilities(request_id="Q9", op="worker.capabilities"))
    fake_ends.close()
    monkeypatch.setattr(
        "portev.worker.serve.request_in",
        lambda _line: SimpleNamespace(op="worker.unknown", request_id="Q9"),
    )
    served(fake_ends)
    (refused,) = fake_ends.read_back()
    assert isinstance(refused, Refused)
    assert (refused.code, refused.run_id, refused.request_id) == (
        protocol.NOT_LOADED,
        None,
        "Q9",
    )

    loaded_fake = Ends()
    loaded_fake.send(the_load(the_scenario))
    loaded_fake.send(WorkerCapabilities(request_id="Q10", op="worker.capabilities"))
    loaded_fake.close()
    real_request_in = protocol.request_in
    calls = 0

    def _second_unknown(line: str) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            return SimpleNamespace(op="worker.unknown", request_id="Q10")
        return real_request_in(line)

    monkeypatch.setattr("portev.worker.serve.request_in", _second_unknown)
    served(loaded_fake)
    (bad_after_load,) = loaded_fake.read_back()
    assert isinstance(bad_after_load, Refused)
    assert (bad_after_load.code, bad_after_load.run_id, bad_after_load.request_id) == (
        protocol.BAD_REQUEST,
        RUN,
        "Q10",
    )


def test_step_refusal_and_cancel_or_snapshot_on_finished_run(the_scenario) -> None:
    replies = answered(
        the_load(the_scenario),
        the_advance("Q2", to_min=30.0),
        the_advance("Q3", to_min=5.0),
        the_advance("Q4", to_min=480.0),
        RunCancel(request_id="Q5", op="run.cancel"),
        RunSnapshot(request_id="Q6", op="run.snapshot"),
    ).read_back()

    refusals = [r for r in replies if isinstance(r, Refused)]
    assert [(r.request_id, r.code) for r in refusals] == [
        ("Q3", "failed"),
        ("Q5", "run_ended"),
        ("Q6", "run_ended"),
    ]


def test_cancel_drained_before_first_step_refuses_both_requests(the_scenario) -> None:
    ends = Ends(keeps_up=True)
    ends.send(the_load(the_scenario))
    ends.send(the_advance("Q2", to_min=30.0))
    ends.send(RunCancel(request_id="QC", op="run.cancel"))
    ends.send(THE_END)

    served(ends)
    replies = ends.read_back()

    assert len(replies) == 2 and all(isinstance(r, Refused) for r in replies)
    assert [r.request_id for r in replies] == ["QC", "Q2"]


def test_backpressure_handles_invalid_line_capabilities_and_shutdown(the_scenario) -> None:
    ends, serving, first = advance_while_the_api_keeps_nothing(the_scenario, limit=2)
    with serving:
        ends.send("not json at all")
        ends.send(WorkerCapabilities(request_id="QCAP", op="worker.capabilities"))
        after = ends.wait_for(len(first) + 2)
        ends.send(THE_END)
        serving._thread.join(timeout=1.0)

    assert isinstance(after[-2], Refused) and after[-2].code == "bad_request"
    assert isinstance(after[-1], CapabilitiesReply) and after[-1].request_id == "QCAP"


def test_worker_handles_run_observe_when_idle_and_between_steps(the_scenario) -> None:
    veh = the_scenario["vehicles"][0]["vehicle_id"]
    task = the_scenario["tasks"][0]["task_id"]
    obs_missing = {
        "source": "quality_case",
        "event_id": "Q-IDLE",
        "entity_type": "vehicle",
        "entity_id": veh,
        "field": "initial_soc_pct",
        "value": None,
        "fault_type": "missing_soc",
    }
    obs_dup = {
        "source": "quality_case",
        "event_id": "Q-MID",
        "entity_type": "task",
        "entity_id": task,
        "field": "task_id",
        "fault_type": "duplicate_task",
    }

    # Idle run.observe after initial start + refused bad entity.
    replies = answered(
        the_load(the_scenario),
        the_advance("Q1"),
        RunObserve(request_id="QO1", op="run.observe", observation=obs_missing),
        RunObserve(
            request_id="QO2",
            op="run.observe",
            observation={**obs_missing, "event_id": "Q-BAD", "entity_id": "NOPE"},
        ),
    ).read_back()
    obs_reply = replies[1]
    bad_reply = replies[2]
    assert isinstance(obs_reply, Batch)
    assert (obs_reply.request_id, obs_reply.stop, obs_reply.final) == (
        "QO1",
        protocol.OBSERVED,
        True,
    )
    assert len(obs_reply.receipts) == 1 and obs_reply.receipts[0].outcome == "quarantined"
    assert isinstance(bad_reply, Refused) and bad_reply.code == protocol.CANNOT_OBSERVE

    # Mid-advance run.observe handled between decision steps.
    def _send_observe(ends: Ends, _: Batch) -> None:
        ends.send(RunObserve(request_id="QOMID", op="run.observe", observation=obs_dup))

    mid_batches = kept(advanced_with(the_scenario, _send_observe).read_back())
    observed = [b for b in mid_batches if b.stop == protocol.OBSERVED]
    assert len(observed) == 1
    assert observed[0].request_id == "QOMID"
    assert len(observed[0].receipts) == 1 and observed[0].receipts[0].outcome == "duplicate"
