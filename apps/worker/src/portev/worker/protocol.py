"""The messages of the worker as lines of JSON, and the names they call things by.

A message is a model of the contracts, written as one line of JSON with all of
its fields in it, and read back the same way. The names here are those of the
contracts, repeated where the worker and the API branch on them.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from pydantic.type_adapter import TypeAdapter

from portev.contracts import WorkerReply, parse_worker_request

# The requests, by `op`.
LOAD = "run.load"
ADVANCE = "run.advance"
INJECT = "run.inject"
OBSERVE = "run.observe"
CANCEL = "run.cancel"
SNAPSHOT = "run.snapshot"
ACK = "batch.ack"
CAPABILITIES = "worker.capabilities"
SHUTDOWN = "worker.shutdown"

# The replies, by `kind`.
BATCH = "batch"
REFUSED = "refused"
CAPABILITIES_SAID = "capabilities"
HEARTBEAT = "heartbeat"

# Why a run stands where a batch leaves it.
AT_A_DECISION_POINT = "decision_point"
TIME_REACHED = "time_reached"
SHIFT_END = "shift_end"
CANCELLED = "cancelled"
TIMED_OUT = "timeout"
INJECTED = "injected"
OBSERVED = "observed"

# Why the worker refuses a request.
UNKNOWN_POLICY = "unknown_policy"
NOT_LOADED = "not_loaded"
RUN_ENDED = "run_ended"
CANNOT_INJECT = "cannot_inject"
CANNOT_OBSERVE = "cannot_observe"
NO_REASON = "no_reason"
BAD_REQUEST = "bad_request"
FAILED = "failed"

StopName = Literal[
    "decision_point", "time_reached", "shift_end", "cancelled", "timeout", "injected", "observed"
]
"""Why a run stands where a batch leaves it, as the contract says it."""
OutcomeName = Literal["completed", "cancelled", "failed"]
RefusalCode = Literal[
    "unknown_policy",
    "not_loaded",
    "run_ended",
    "cannot_inject",
    "cannot_observe",
    "no_reason",
    "bad_request",
    "failed",
]


class NotALine(ValueError):
    """What came in is not a message of the contract."""


def line_of(message: BaseModel) -> str:
    """A message as one line of JSON, with every field of it in."""
    said: dict[str, Any] = json.loads(
        message.model_dump_json()
    )  # through JSON once, so that a datetime or an enum is as it is sent
    return json.dumps(said, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def request_in(line: str) -> Any:
    """The request a line carries.

    Raises ``NotALine`` when the line is not JSON or not a request of the
    contract: the worker says so and goes on.
    """
    try:
        return parse_worker_request(json.loads(line))
    except (ValueError, ValidationError) as caught:
        raise NotALine(str(caught)) from caught


_REPLIES: TypeAdapter[WorkerReply] = TypeAdapter(WorkerReply)


def reply_in(line: str) -> Any:
    """The reply a line carries, for whoever reads what a worker wrote.

    Raises ``NotALine`` when the line is not JSON or not a reply of the
    contract.
    """
    try:
        return _REPLIES.validate_json(line)
    except ValueError as caught:
        raise NotALine(str(caught)) from caught
