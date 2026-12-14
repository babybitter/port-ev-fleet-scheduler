"""The messages of the worker as lines of JSON: one message to a line, read back the same."""

from __future__ import annotations

import json
from typing import Any, Literal, get_args, get_origin

import pytest

from portev.contracts import Batch, Heartbeat, Refused, WorkerReply, WorkerRequest, WorkerShutdown
from portev.worker import protocol
from portev.worker.protocol import NotALine
from tests.support.worker import a_held, the_load

NOT_A_REQUEST = [
    "",
    "not json at all",
    "[]",
    '{"request_id": "Q1", "op": "run.advance", "to_min": null, "time_limit_s": null, "more": 1}',
    '{"request_id": "Q1", "op": "no.such.request"}',
    '{"op": "run.advance", "to_min": null, "time_limit_s": null}',
    '{"request_id": "Q1", "op": "run.advance", "to_min": -1.0, "time_limit_s": null}',
]
NOT_A_REPLY = [
    "",
    "{",
    '{"kind": "batch"}',
    '{"kind": "no.such.kind", "request_id": null}',
    '{"kind": "heartbeat", "request_id": null, "at_ms": 1, "extra": true}',
]


def the_names(annotation: Any) -> set[str]:
    """The strings an annotation of the contract names: a literal, or one that may be none."""
    if get_origin(annotation) is Literal:
        return set(get_args(annotation))
    return {
        name
        for part in get_args(annotation)
        if get_origin(part) is Literal
        for name in get_args(part)
    }


def the_members(union: Any) -> list[Any]:
    """The models a union of the contract is made of."""
    (members, *_rest) = get_args(union)
    return list(get_args(members))


# --- a line, out and in ------------------------------------------------------------------------


def test_a_message_is_one_line_of_json_with_every_field_of_it_in() -> None:
    beat = Heartbeat(kind="heartbeat", request_id=None, at_ms=12)

    line = protocol.line_of(beat)

    assert "\n" not in line
    assert line == '{"kind":"heartbeat","request_id":null,"at_ms":12}'
    assert protocol.reply_in(line) == beat


def test_what_is_said_in_another_alphabet_is_written_as_it_is_read() -> None:
    refused = Refused(kind="refused", request_id="Q1", run_id=None, code="failed", message="港区")

    line = protocol.line_of(refused)

    assert "港区" in line
    assert protocol.reply_in(line) == refused


def test_a_request_is_read_back_as_its_model(the_scenario) -> None:
    load = the_load(the_scenario)

    assert protocol.request_in(protocol.line_of(load)) == load


def test_a_line_is_never_more_than_one_message() -> None:
    one = json.dumps({"request_id": "Q1", "op": "worker.shutdown"})

    with pytest.raises(NotALine):
        protocol.request_in(one + "\n" + one)


@pytest.mark.parametrize("line", NOT_A_REQUEST)
def test_what_is_not_a_request_says_so_and_names_why(line: str) -> None:
    with pytest.raises(NotALine) as not_a_line:
        protocol.request_in(line)

    assert str(not_a_line.value)


@pytest.mark.parametrize("line", NOT_A_REPLY)
def test_what_is_not_a_reply_says_so(line: str) -> None:
    with pytest.raises(NotALine):
        protocol.reply_in(line)


def test_a_request_is_not_a_reply_and_the_other_way_round() -> None:
    shutdown = WorkerShutdown(request_id="Q1", op="worker.shutdown")
    beat = Heartbeat(kind="heartbeat", request_id=None, at_ms=1)

    with pytest.raises(NotALine):
        protocol.reply_in(protocol.line_of(shutdown))
    with pytest.raises(NotALine):
        protocol.request_in(protocol.line_of(beat))


# --- the names the worker and the API branch on ------------------------------------------------


def test_every_request_and_every_reply_is_one_the_worker_knows() -> None:
    """The worker and the API branch on names repeated in ``protocol``.

    A typo there would be a message nobody answers.
    """
    requests = {
        protocol.LOAD,
        protocol.ADVANCE,
        protocol.INJECT,
        protocol.OBSERVE,
        protocol.CANCEL,
        protocol.SNAPSHOT,
        protocol.ACK,
        protocol.CAPABILITIES,
        protocol.SHUTDOWN,
    }
    replies = {protocol.BATCH, protocol.REFUSED, protocol.CAPABILITIES_SAID, protocol.HEARTBEAT}

    assert requests == {
        name
        for model in the_members(WorkerRequest)
        for name in the_names(model.model_fields["op"].annotation)
    }
    assert replies == {
        name
        for model in the_members(WorkerReply)
        for name in the_names(model.model_fields["kind"].annotation)
    }


def test_stops_outcomes_and_refusals_are_named_as_the_contract_names_them() -> None:
    stops = {
        protocol.AT_A_DECISION_POINT,
        protocol.TIME_REACHED,
        protocol.SHIFT_END,
        protocol.CANCELLED,
        protocol.TIMED_OUT,
        protocol.INJECTED,
        protocol.OBSERVED,
    }
    codes = {
        protocol.UNKNOWN_POLICY,
        protocol.NOT_LOADED,
        protocol.RUN_ENDED,
        protocol.CANNOT_INJECT,
        protocol.CANNOT_OBSERVE,
        protocol.NO_REASON,
        protocol.BAD_REQUEST,
        protocol.FAILED,
    }

    assert stops == the_names(Batch.model_fields["stop"].annotation)
    assert codes == the_names(Refused.model_fields["code"].annotation)
    assert set(get_args(protocol.OutcomeName)) == the_names(
        Batch.model_fields["outcome"].annotation
    )


def test_every_batch_of_a_whole_shift_reads_back_from_its_line(the_scenario) -> None:
    held = a_held(the_scenario)

    batches = 0
    while not held.finished:
        line = protocol.line_of(held.batch_of_step("Q", held.step(None)))
        batches += 1
        assert protocol.reply_in(line).run_id == held.run_id

    assert batches > 1
