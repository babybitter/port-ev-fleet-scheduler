"""The worker as the API starts it, and the worker run as a module.

A child process on a pipe, and ``python -m portev.worker`` over its standard
input and output.

The loop of the worker is tried in memory elsewhere (``test_serve.py``). What
is tried here is what only a process shows: that a child spawned the way the
API spawns one serves the protocol over the pipe, that it ends when the pipe
does or when it is asked to, and that ``python -m portev.worker`` speaks the
same lines over its standard input and output.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from multiprocessing import get_context
from multiprocessing.process import BaseProcess
from multiprocessing.synchronize import Event
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from portev.contracts import (
    Batch,
    BatchAck,
    CapabilitiesReply,
    Heartbeat,
    RunLoad,
    WorkerCapabilities,
    WorkerShutdown,
)
from portev.dispatch import names
from portev.worker import protocol
from portev.worker.entry import serve
from portev.worker.identity import code_fingerprint
from tests.support.worker import SOON, the_advance, the_load

ROOT = Path(__file__).resolve().parents[3]
FIRST_ANSWER = 120.0
"""Seconds given for the first answer of a child: it imports the kernels before it serves."""
WHAT_CAN_YOU_DO = WorkerCapabilities(request_id="Q1", op="worker.capabilities")


class _PipeEnd(Protocol):
    """Cross-platform subset of ``Connection`` / ``PipeConnection`` returned by ``ctx.Pipe()``."""

    def poll(self, timeout: float = 0.0) -> bool: ...
    def recv(self) -> Any: ...
    def send(self, obj: Any) -> None: ...
    def close(self) -> None: ...


@dataclass
class Child:
    """A worker child process as the API starts one, with the end of the API's pipe."""

    mine: _PipeEnd
    process: BaseProcess

    def send(self, request: BaseModel) -> None:
        self.mine.send(protocol.line_of(request))

    def ask(self, request: Any, *, wait_s: float = SOON) -> list[Any]:
        """Hand `request` to the child and read its last word on it, with all that came before.

        Nothing is answered to a run taken in. Every batch on the way of an
        advance is said kept as the API would say it, so that a long one is
        not held at the limit of batches not said kept.
        """
        self.send(request)
        if isinstance(request, (RunLoad, WorkerShutdown)):
            return []
        said: list[Any] = []
        while True:
            if not self.mine.poll(wait_s):
                raise AssertionError(f"the child said nothing more on {request.request_id}: {said}")
            reply = protocol.reply_in(self.mine.recv())
            if isinstance(reply, Heartbeat):
                continue
            assert reply.request_id == request.request_id, reply
            said.append(reply)
            if isinstance(reply, Batch) and not reply.final:
                assert reply.last_seq is not None
                self.send(BatchAck(request_id="A", op="batch.ack", through_seq=reply.last_seq))
                wait_s = SOON
                continue
            return said

    def the_code_it_ends_with(self) -> int | None:
        """Close the pipe and wait for the child to end; kill it if it does not."""
        self.mine.close()
        self.process.join(SOON)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(SOON)
        return self.process.exitcode


@contextmanager
def a_child() -> Iterator[Child]:
    """A worker child process, started the way the API starts one."""
    context_getter = get_context("spawn")
    mine, theirs = context_getter.Pipe()
    stop: Event = context_getter.Event()
    process = context_getter.Process(target=serve, args=(theirs, stop), name="portev-worker")
    process.start()
    theirs.close()
    child = Child(mine, process)
    try:
        yield child
    finally:
        child.the_code_it_ends_with()
        process.close()


def test_a_child_spawned_the_way_the_api_spawns_one_serves_the_protocol_over_the_pipe(
    the_scenario,
) -> None:
    with a_child() as child:
        (told,) = child.ask(WHAT_CAN_YOU_DO, wait_s=FIRST_ANSWER)
        assert isinstance(told, CapabilitiesReply)
        # The same source as the process that started it.
        assert told.code_fingerprint == code_fingerprint()
        # What the child says is the registry of the child, whatever optional
        # extras that environment has (see test_identity for the same list).
        assert [policy.name for policy in told.policies] == list(names())
        assert "rl_policy" in names() or importlib.util.find_spec("portev.rl") is None

        child.ask(the_load(the_scenario), wait_s=FIRST_ANSWER)
        batches = child.ask(the_advance("Q2", to_min=30.0))

    assert batches[-1].final and batches[-1].stop == "time_reached"
    numbers = [event.seq for batch in batches for event in batch.events]
    assert numbers == list(range(1, len(numbers) + 1))


def test_when_the_pipe_is_closed_the_child_ends_by_itself() -> None:
    with a_child() as child:
        child.ask(WHAT_CAN_YOU_DO, wait_s=FIRST_ANSWER)

        assert child.the_code_it_ends_with() == 0


def test_asked_to_shut_down_the_child_ends(the_scenario) -> None:
    with a_child() as child:
        child.ask(the_load(the_scenario), wait_s=FIRST_ANSWER)
        child.ask(the_advance("Q2"))

        child.send(WorkerShutdown(request_id="Q9", op="worker.shutdown"))
        child.process.join(SOON)

        assert child.process.exitcode == 0


def test_the_module_runs_the_worker_over_its_standard_input_and_output(the_scenario) -> None:
    # Handed over all at once, as a file of requests would be: each is answered in its turn.
    asked = [
        WHAT_CAN_YOU_DO,
        the_load(the_scenario),
        the_advance("Q2"),
        the_advance("Q3"),
        WorkerShutdown(request_id="Q9", op="worker.shutdown"),
    ]

    done = subprocess.run(
        [sys.executable, "-m", "portev.worker"],
        input="".join(protocol.line_of(request) + "\n" for request in asked),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=FIRST_ANSWER,
        cwd=ROOT,
        check=False,
    )

    assert (done.returncode, done.stderr) == (0, "")
    said = [
        reply
        for reply in map(protocol.reply_in, done.stdout.splitlines())
        if not isinstance(reply, Heartbeat)
    ]
    told, first, second = said
    assert isinstance(told, CapabilitiesReply) and told.request_id == "Q1"
    assert (first.request_id, first.final, first.stop) == ("Q2", True, "decision_point")
    assert (second.request_id, second.final, second.stop) == ("Q3", True, "decision_point")
    assert second.events[0].seq == first.last_seq + 1
