"""What the tests of the worker share. Nothing here is a test.

A worker reads lines from one end and writes them to another
(``portev.worker.serve``). Here are two ends in memory, the clock the tests
move by hand, a run taken into a worker on a scenario of the data set, a
worker run over a list of requests, and a worker serving on a thread of its
own for as long as a test needs it to.
"""

from __future__ import annotations

import contextlib
import json
import queue
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import Any

from pydantic import BaseModel

from portev.contracts import (
    Batch,
    BatchAck,
    CapabilitiesReply,
    Heartbeat,
    Refused,
    RunAdvance,
    RunLoad,
    WorkerShutdown,
    parse_worker_reply,
)
from portev.worker import protocol
from portev.worker.serve import GONE, Worker
from portev.worker.session import HeldRun

RUN = "R-TEST00000001"
SEED = 20261212
POLICY = "fcfs_baseline"
SOON = 60.0
"""Seconds a test gives a worker to answer before it has failed.

A child process imports the kernels before it answers anything.
"""
THE_END = WorkerShutdown(request_id="Q-END", op="worker.shutdown")
"""How a test ends a worker it ran in its own thread: asked to shut down, as the API asks one."""
QUICK = {"tick_s": 0.005, "heartbeat_s": None}
"""A worker for a test looks often, and beats only when the test is about the beating."""


class Ticks:
    """A clock for the tests: it says where it stands, and stands a step further at every look."""

    def __init__(self, *, step_s: float = 0.0, now: float = 1000.0) -> None:
        self.now = now
        self.step_s = step_s

    def __call__(self) -> float:
        said = self.now
        self.now += self.step_s
        return said


def a_held(
    scenario: Mapping[str, Any],
    *,
    state: Mapping[str, Any] | None = None,
    run_id: str = RUN,
    policy: str = POLICY,
    clock: Callable[[], float] | None = None,
) -> HeldRun:
    """A run taken into a worker on `scenario`."""
    return HeldRun(
        run_id=run_id,
        scenario=scenario,
        policy=policy,
        config=None,
        seed=SEED,
        state=state,
        clock=Ticks() if clock is None else clock,
    )


def the_load(
    scenario: Mapping[str, Any],
    *,
    request_id: str = "Q1",
    run_id: str = RUN,
    policy: str = POLICY,
    state: Mapping[str, Any] | None = None,
) -> RunLoad:
    """The request that takes a run into a worker on `scenario`."""
    return RunLoad(
        request_id=request_id,
        op="run.load",
        run_id=run_id,
        scenario=dict(scenario),
        policy=policy,
        config=None,
        seed=SEED,
        state=None if state is None else dict(state),
    )


def the_advance(
    request_id: str = "Q2", *, to_min: float | None = None, time_limit_s: float | None = None
) -> RunAdvance:
    """The request that advances a run to its next decision point, or to `to_min`."""
    return RunAdvance(
        request_id=request_id, op="run.advance", to_min=to_min, time_limit_s=time_limit_s
    )


class Ends:
    """Two ends in memory: the lines a worker reads, and those it writes.

    ``on_write`` is called with each line as it is written, before the worker
    goes on: a test puts a request in by it at the very moment the worker has
    answered the one before. The answers to the requests named in
    ``ignoring`` are not shown by ``read_back``.

    An API keeps what it is handed and says so. With ``keeps_up`` the ends do
    the same, batch for batch, as ``served`` has them: a worker then hands
    over all of a long advance. Without it nothing is said kept, and a worker
    stops advancing at its limit of batches not said kept.
    """

    def __init__(
        self,
        *,
        on_write: Callable[[str], None] | None = None,
        ignoring: set[str] | None = None,
        keeps_up: bool = False,
    ) -> None:
        self._incoming: queue.Queue[str | None] = queue.Queue()
        self._written: list[tuple[float, str]] = []
        self._said = threading.Lock()
        self.on_write = on_write
        self._ignoring = ignoring or set()
        self.keeps_up = keeps_up
        self.read_gone = False
        self.write_gone = False

    def send(self, message: BaseModel | Mapping[str, Any] | str) -> None:
        """Put a request in, as the API would: one message, one line."""
        if isinstance(message, BaseModel):
            message = protocol.line_of(message)
        elif not isinstance(message, str):
            message = json.dumps(message)
        self._incoming.put(message)

    def close(self) -> None:
        """Say there is no more to read: what the worker reads next is the end."""
        self._incoming.put(None)

    def read(self, wait_s: float) -> str | None:
        if self.read_gone:
            raise EOFError
        try:
            line = self._incoming.get(timeout=wait_s)
        except queue.Empty:
            return None
        if line is None:
            self.read_gone = True
            raise EOFError
        return line

    def write(self, line: str) -> None:
        if self.write_gone:
            raise BrokenPipeError("the end written to is gone")
        with self._said:
            self._written.append((time.monotonic(), line))
        if self.on_write is not None:
            self.on_write(line)
        if self.keeps_up:
            reply = protocol.reply_in(line)
            if isinstance(reply, Batch) and not reply.final and reply.last_seq is not None:
                said_kept(self, reply.last_seq)

    def written(self) -> list[str]:
        with self._said:
            return [line for _, line in self._written]

    def said_at(self) -> list[float]:
        """When each line was written, as the clock of the machine has it."""
        with self._said:
            return [at for at, _ in self._written]

    def read_all(self) -> list[Any]:
        """What was written, as the messages of the contract, heartbeats too."""
        return [protocol.reply_in(line) for line in self.written()]

    def read_back(self) -> list[Any]:
        """What was written as the messages of the contract, heartbeats and the ignored aside."""
        return [
            reply
            for reply in self.read_all()
            if not isinstance(reply, Heartbeat)
            and getattr(reply, "request_id", None) not in self._ignoring
        ]

    def wait_for(self, count: int, *, timeout_s: float = SOON) -> list[Any]:
        """Wait until `count` messages other than heartbeats were written, and give them."""
        return self._wait_until(
            lambda replies: len(replies) >= count, f"{count} messages", timeout_s
        )

    def wait_for_the_end(self, *, timeout_s: float = SOON) -> list[Any]:
        """Wait until a final batch was written, and give everything written up to it."""
        return self._wait_until(_ended, "a final batch", timeout_s)

    def _wait_until(
        self, until: Callable[[list[Any]], bool], what: str, timeout_s: float
    ) -> list[Any]:
        deadline = time.monotonic() + timeout_s
        while True:
            replies = self.read_back()
            if until(replies):
                return replies
            if time.monotonic() > deadline:
                raise AssertionError(f"the worker never wrote {what}: {len(replies)} written")
            time.sleep(0.005)


def _ended(replies: list[Any]) -> bool:
    return any(isinstance(reply, Batch) and reply.final for reply in replies)


def said_kept(ends: Ends, through_seq: int) -> None:
    """What the API says when it has kept every batch up to the one ending at `through_seq`."""
    ends.send(BatchAck(request_id="A", op="batch.ack", through_seq=through_seq))


def served(ends: Ends, **options: Any) -> None:
    """Run a worker on the ends of `ends`, in the test's own thread, until it is told to shut down.

    The ends keep up with the worker: every batch is said kept as it is handed over.
    """
    ends.keeps_up = True
    with contextlib.suppress(*GONE):
        Worker(ends.read, ends.write, **{**QUICK, **options}).serve()


def answered(*requests: BaseModel | Mapping[str, Any] | str, **options: Any) -> Ends:
    """The ends a worker answered `requests` on: handed to it one after another.

    As the API hands them: each once the one before is answered. A request
    whose answer is many batches is answered with all of them, every batch
    said kept as the API would. The worker is then asked to shut down; the
    answer to that, if it gave one, is not shown by ``read_back``.
    """
    ends = Ends(ignoring={THE_END.request_id}, keeps_up=True)
    waiting = [*requests, THE_END]

    def hand_over_the_next() -> None:
        while waiting:
            request = waiting.pop(0)
            ends.send(request)
            # Nothing is answered to a run taken in: the request after it may go in at once.
            if not isinstance(request, RunLoad):
                return

    def on_write(line: str) -> None:
        if _answered(line):
            hand_over_the_next()

    hand_over_the_next()
    ends.on_write = on_write
    served(ends, **options)
    return ends


def _answered(line: str) -> bool:
    """Whether a line written is the last word on the request it names."""
    reply = protocol.reply_in(line)
    if isinstance(reply, (Batch, Refused, CapabilitiesReply)):
        return not isinstance(reply, Batch) or reply.final
    return False


def kept(replies: list[Any]) -> list[Batch]:
    """The batches among what a worker answered."""
    return [reply for reply in replies if isinstance(reply, Batch)]


def the_events_of(batch: Batch) -> list[tuple[int, float, str, str, dict[str, Any]]]:
    """What a batch says, event by event: number, minute, type, its subject and its payload."""
    return [
        (event.seq, event.t, event.type, event.entity, dict(event.payload))
        for event in batch.events
    ]


class Serving(AbstractContextManager["Serving"]):
    """A worker on a thread of its own, for as long as a test needs it.

    Ended by ``stop`` or by the end of the ``with``: the worker is asked to
    end its loop between two steps, and the thread is waited for. What the
    worker died of is raised here, so that a worker that broke is not taken
    for one that answered nothing.
    """

    def __init__(self, ends: Ends, **options: Any) -> None:
        self.ends = ends
        self._started = False
        self._stop = threading.Event()
        self.worker = Worker(
            ends.read, ends.write, stopping=self._stop.is_set, **{**QUICK, **options}
        )
        self._thread = threading.Thread(target=self._serve, name="worker-under-test")
        self.died_of: BaseException | None = None

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def _serve(self) -> None:
        try:
            self.worker.serve()
        except GONE:
            pass
        except BaseException as caught:
            self.died_of = caught

    def stop(self) -> None:
        self._stop.set()

    def end(self) -> None:
        self._stop.set()
        self._thread.join(SOON)
        if self._thread.is_alive():
            raise AssertionError("the worker did not end when it was asked to")
        if self.died_of is not None:
            raise self.died_of

    def __enter__(self) -> Serving:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.end()


def of_the_reply(line: str) -> Any:
    """One written line read back as the message of the contract."""
    return parse_worker_reply(json.loads(line))
