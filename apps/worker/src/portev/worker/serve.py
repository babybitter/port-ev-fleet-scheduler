"""The worker's loop: a request in, what it asks for out, until it is told to stop.

Four of the six rules of the roadmap ("三个最容易卡壳的环节") are kept here:

- The worker does no I/O: it reads lines from the ``read`` it is given and
  writes lines to the ``write`` it is given, whatever carries them.
- Cancellation and time limits are cooperative. A request to cancel the run is
  read while the run is being advanced and takes effect at its next decision
  point; a time limit is looked at there too. A step is never cut short in
  the middle.
- There is backpressure. The worker counts the batches it handed over that
  the API has not said to have kept, and at its limit it stops advancing until
  some are acknowledged.
- Requests are answered in the order they are asked. What comes in while a
  request is at it is taken at once when it is meant for between two steps
  (an acknowledgement, a disturbance, a cancellation), and waits its turn
  otherwise.
- It is recoverable. Every batch carries the state of the run as the kernel
  saves it, so that a worker lost at any point is replaced from the last batch
  that was kept.

A thread of its own sends a heartbeat while the worker serves, so that a
worker busy over one long step is not mistaken for one that is gone.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from portev.contracts import Heartbeat, Refused
from portev.worker import protocol
from portev.worker.identity import MAX_UNACKNOWLEDGED, capabilities
from portev.worker.protocol import NotALine, RefusalCode, StopName, request_in
from portev.worker.session import HeldRun, Refusal

Reader = Callable[[float], str | None]
"""Reads the next line, waiting up to the given seconds; None when none came."""
Writer = Callable[[str], None]
"""Sends a line. Called from more than one thread: it has to be safe to."""
GONE = (EOFError, OSError)
"""What reading or writing raises when the other end is no longer there."""


class Worker:
    """A simulation worker on two ends: what it reads requests from and writes replies to.

    ``stopping`` says whether the worker is to end its loop, and is looked at
    between two steps and while it waits. ``heartbeat_s`` of None keeps the
    worker from beating.
    """

    def __init__(
        self,
        read: Reader,
        write: Writer,
        *,
        stopping: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
        heartbeat_s: float | None = 1.0,
        tick_s: float = 0.2,
        max_unacknowledged: int = MAX_UNACKNOWLEDGED,
    ) -> None:
        self._read = read
        self._write = write
        self._stopping = stopping
        self._clock = clock
        self._heartbeat_s = heartbeat_s
        self._tick_s = tick_s
        self._max_unacknowledged = max_unacknowledged
        self._held: HeldRun | None = None
        self._waiting: set[int] = set()
        """The last event of each batch handed over and not yet said to be kept."""
        self._queued: deque[str] = deque()
        """Requests read while another was at it, to be answered in their turn."""
        self._cancelling: Any = None
        """The request to cancel the run, from the moment it is read to the next decision point."""
        self._over = threading.Event()
        """Set when the loop ends, and what the thread that beats waits on between two beats."""
        self._heart: threading.Thread | None = None
        self._shutdown = False

    @property
    def holding(self) -> str | None:
        """The run the worker holds; None while it holds none."""
        return None if self._held is None else self._held.run_id

    @property
    def max_unacknowledged(self) -> int:
        """How many batches handed over and not said kept the worker stops advancing at."""
        return self._max_unacknowledged

    @property
    def unacknowledged(self) -> int:
        """How many batches are handed over and not yet said to be kept."""
        return len(self._waiting)

    def serve(self) -> None:
        """Answer the requests as they come, until told to stop or the end it reads from is gone."""
        if self._heartbeat_s is not None:
            self._heart = threading.Thread(
                target=self._beat,
                args=(self._heartbeat_s,),
                name="portev-worker-heartbeat",
                daemon=True,
            )
            self._heart.start()
        try:
            # Told to shut down, nothing more is read; what was asked before is answered.
            while not self._stopping() and (not self._shutdown or self._queued):
                try:
                    # Asked while another request was at it: answered in its turn.
                    if self._queued:
                        self._take(self._queued.popleft())
                        continue
                    line = self._read(self._tick_s)
                    if line is not None:
                        self._take(line)
                except GONE:
                    break
        finally:
            # The thread that beats is waited for: a line written while the
            # process that hosts the worker is ending would be written into an
            # output being closed.
            self._over.set()
            if self._heart is not None:
                self._heart.join()

    def _beat(self, every_s: float) -> None:
        # ``wait`` says true when the loop is over, and false when the time to
        # beat came round again.
        while not self._over.wait(every_s):
            try:
                self._say(Heartbeat(kind=protocol.HEARTBEAT, request_id=None, at_ms=self._now_ms()))
            except GONE:
                # The end it writes to is gone. The loop finds the same at its
                # next read, and that is what ends the worker.
                return

    def _now_ms(self) -> int:
        return int(self._clock() * 1000.0)

    def _say(self, message: Any) -> None:
        self._write(protocol.line_of(message))

    def _take(self, line: str) -> None:
        """Do what one request asks for."""
        try:
            request = request_in(line)
        except NotALine as caught:
            self._refuse(None, None, protocol.BAD_REQUEST, f"the request cannot be read: {caught}")
            return
        op = request.op
        if op == protocol.CAPABILITIES:
            said = capabilities()
            self._say(said.model_copy(update={"request_id": request.request_id}))
        elif op == protocol.ACK:
            self._acknowledged(request.through_seq)
        elif op == protocol.LOAD:
            self._load(request)
        elif op == protocol.SHUTDOWN:
            self._shutdown = True
        elif self._held is None:
            self._refuse(request, None, protocol.NOT_LOADED, "no run is taken in this worker yet")
        elif op == protocol.ADVANCE:
            self._advance(self._held, request)
        elif op == protocol.INJECT:
            self._inject(self._held, request)
        elif op == protocol.OBSERVE:
            self._observe(self._held, request)
        elif op == protocol.CANCEL:
            self._cancel(self._held, request)
        elif op == protocol.SNAPSHOT:
            self._snapshot(self._held, request)
        else:
            self._refuse(
                request,
                self._held.run_id,
                protocol.BAD_REQUEST,
                f"{op!r} is not a request this worker knows",
            )

    # --- the run ------------------------------------------------------------------------------

    def _load(self, request: Any) -> None:
        if self._held is not None and self._held.run_id != request.run_id:
            self._refuse(
                request,
                self._held.run_id,
                protocol.BAD_REQUEST,
                f"this worker holds run {self._held.run_id}, and not {request.run_id}",
            )
            return
        try:
            held = HeldRun(
                run_id=request.run_id,
                scenario=request.scenario,
                policy=request.policy,
                config=request.config,
                seed=request.seed,
                state=request.state,
                clock=self._clock,
            )
        except Refusal as refusal:
            # What the worker held before, it goes on holding.
            self._refuse(request, request.run_id, refusal.code, refusal.message)
            return
        self._held = held
        # Numbered from the start again, the batches of the run held before are
        # no longer the ones waiting to be said kept.
        self._waiting.clear()
        self._cancelling = None

    def _advance(self, held: HeldRun, request: Any) -> None:
        """Advance the run, a batch for every decision point on the way.

        Asked for no minute, the run is advanced to its next decision point,
        and the batch of it is the last of the request. Asked for a minute,
        every decision point on the way to it is handed over as it is come to,
        and the last batch is the one that reaches the minute or the end of
        the run.

        Between two steps the worker looks at what has come in: an
        acknowledgement, a disturbance, a cancellation. The cancellation and
        the time limit are what end the advance before it meant to.

        At the limit of batches handed over and not said kept, no step is
        taken: the worker waits for an acknowledgement, and goes on taking in
        what comes meanwhile, until some are said kept.
        """
        if held.finished:
            self._refuse(request, held.run_id, protocol.RUN_ENDED, _ended(held))
            return
        limit = None if request.time_limit_s is None else self._clock() + request.time_limit_s
        self._cancelling = None
        to_the_next_decision_point = request.to_min is None
        while True:
            self._drain(self._tick_s if self._at_the_limit() else 0.0)
            if self._cancelling is not None:
                self._end_by_cancelling(held, request, self._cancelling)
                return
            if limit is not None and self._clock() >= limit:
                self._final(held, request.request_id, protocol.TIMED_OUT, [])
                return
            if self._stopping():
                return
            if self._at_the_limit():
                if self._shutdown:
                    # Asked to shut down, and nobody is left to say batches kept.
                    return
                continue
            try:
                step = held.step(request.to_min)
                batch = held.batch_of_step(
                    request.request_id, step, end_here=to_the_next_decision_point
                )
            except Refusal as refusal:
                self._refuse(request, held.run_id, refusal.code, refusal.message)
                return
            self._hand_over(batch)
            if batch.final:
                return

    def _inject(self, held: HeldRun, request: Any) -> None:
        """Let a disturbance into the run. What it says at once is its one batch."""
        try:
            said = held.inject(request.disturbance)
            batch = held.batch(request.request_id, events=said, stop=protocol.INJECTED, final=True)
        except Refusal as refusal:
            self._refuse(request, held.run_id, refusal.code, refusal.message)
            return
        self._say(batch)

    def _observe(self, held: HeldRun, request: Any) -> None:
        """Feed an incoming observation or quality case into the run."""
        try:
            said, receipt = held.observe(request.observation)
            batch = held.batch(
                request.request_id,
                events=said,
                stop=protocol.OBSERVED,
                final=True,
                receipts=(receipt,),
            )
        except Refusal as refusal:
            self._refuse(request, held.run_id, refusal.code, refusal.message)
            return
        self._say(batch)

    def _cancel(self, held: HeldRun, request: Any) -> None:
        if held.finished:
            self._refuse(request, held.run_id, protocol.RUN_ENDED, _ended(held))
        elif not held.started:
            self._refuse(
                request,
                held.run_id,
                protocol.BAD_REQUEST,
                f"run {held.run_id} has not begun, and there is nothing to end",
            )
        else:
            self._end_by_cancelling(held, request, request)

    def _end_by_cancelling(self, held: HeldRun, advanced: Any, cancelling: Any) -> None:
        """End the run where it stands.

        What it says in settling is the answer to the request to cancel. A
        request to advance the run that was at it ends there too, and is told
        so first, with nothing more said: the batch after carries what was.
        """
        try:
            said = held.abort()
            batch = held.batch(
                cancelling.request_id, events=said, stop=protocol.CANCELLED, final=True
            )
        except Refusal as refusal:
            self._refuse(cancelling, held.run_id, refusal.code, refusal.message)
            self._refuse(advanced, held.run_id, refusal.code, refusal.message)
            return
        self._cancelling = None
        if advanced is not cancelling:
            self._final(held, advanced.request_id, protocol.CANCELLED, [])
        self._say(batch)

    def _snapshot(self, held: HeldRun, request: Any) -> None:
        """Hand over the state of the run as it stands: a batch that says nothing."""
        if held.finished:
            self._refuse(request, held.run_id, protocol.RUN_ENDED, _ended(held))
            return
        self._final(held, request.request_id, protocol.AT_A_DECISION_POINT, [])

    def _final(self, held: HeldRun, request_id: str, stop: StopName, events: list) -> None:
        """Hand over the last batch of a request: final, and of no decision point."""
        self._say(held.batch(request_id, events=events, stop=stop, final=True))

    def _hand_over(self, batch: Any) -> None:
        self._say(batch)
        if not batch.final and batch.last_seq is not None:
            self._waiting.add(batch.last_seq)

    def _refuse(self, request: Any, run_id: str | None, code: RefusalCode, message: str) -> None:
        self._say(
            Refused(
                kind=protocol.REFUSED,
                request_id=None if request is None else request.request_id,
                run_id=run_id,
                code=code,
                message=message,
            )
        )

    def _acknowledged(self, through_seq: int) -> None:
        """Take every batch up to `through_seq` off the mind: the API has kept them."""
        self._waiting = {last for last in self._waiting if last > through_seq}

    # --- what comes in while a request is at it -------------------------------------------------

    def _at_the_limit(self) -> bool:
        """Whether as many batches are waiting to be said kept as the worker hands over at most."""
        return len(self._waiting) >= self._max_unacknowledged

    def _drain(self, wait_s: float) -> None:
        """Take in everything that has come in since the step before.

        The first of it is waited for up to `wait_s`; the rest is read as it lies.
        """
        line = self._read(wait_s)
        while line is not None:
            self._between_steps(line)
            line = self._read(0.0)

    def _between_steps(self, line: str) -> None:
        """Take a request read between two steps of an advance."""
        try:
            request = request_in(line)
        except NotALine as caught:
            self._refuse(None, None, protocol.BAD_REQUEST, f"the request cannot be read: {caught}")
            return
        held = self._held
        if request.op == protocol.ACK:
            self._acknowledged(request.through_seq)
        elif request.op == protocol.CANCEL and held is not None and not held.finished:
            self._cancelling = request
        elif request.op == protocol.INJECT and held is not None and not held.finished:
            self._inject(held, request)
        elif request.op == protocol.OBSERVE and held is not None and not held.finished:
            self._observe(held, request)
        elif request.op == protocol.CAPABILITIES:
            self._take(line)
        elif request.op == protocol.SHUTDOWN:
            # Taken as said: the worker answers the request at hand to its end,
            # and then ends its loop. What it is told by ``stopping`` is other:
            # to end between two steps, whatever is at hand.
            self._shutdown = True
        else:
            # Meant for the run as it stands after the request at hand, and
            # not for between two steps of it.
            self._queued.append(line)


def _ended(held: HeldRun) -> str:
    return f"run {held.run_id} ended as {held.engine.outcome}"
