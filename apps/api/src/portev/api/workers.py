"""Pool and supervision of child simulation worker processes.

The API never loads the simulation or dispatch kernels itself: it spawns child
processes targeting ``portev.worker.entry.serve`` over multiprocessing pipes and
drives them via the versioned worker protocol. Each live worker has a dedicated
reader thread draining its pipe continuously so the child never blocks on a full
OS pipe buffer while sending batches or heartbeats.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable
from multiprocessing import get_context
from multiprocessing.process import BaseProcess
from multiprocessing.synchronize import Event
from typing import Any

from pydantic import BaseModel

from portev.api.settings import Settings
from portev.contracts import (
    Capabilities,
    CapabilitiesReply,
    Heartbeat,
    Refused,
    WorkerCapabilities,
    WorkerShutdown,
    the_capabilities,
)
from portev.worker.entry import serve as worker_entry
from portev.worker.protocol import NotALine, line_of, reply_in

LOG = logging.getLogger("portev.api")

_POLL_INTERVAL_S = 0.05
_SHUTDOWN_WAIT_S = 2.0


class _Sentinel:
    """Internal queue marker distinguishing pipe EOF from read timeout."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


EOF = _Sentinel("EOF")
TIMEOUT = _Sentinel("TIMEOUT")


class WorkerError(RuntimeError):
    """Base error for failures talking to a simulation worker child process."""


class _ProbeDisconnected(WorkerError):
    """The worker closed the pipe before the initial, read-only handshake."""


class PoolExhaustedError(WorkerError):
    """All worker slots are currently busy running jobs."""


class WorkerHandle:
    """One child worker process together with its pipe and reader thread."""

    def __init__(
        self,
        *,
        first_reply_timeout_s: float,
        heartbeat_timeout_s: float,
        clock: Callable[[], float] = time.monotonic,
        warm: bool = False,
    ) -> None:
        self._clock = clock
        self._first_reply_timeout_s = first_reply_timeout_s
        self._heartbeat_timeout_s = heartbeat_timeout_s
        self._warm = warm
        self._send_lock = threading.Lock()
        self._replies: queue.Queue[Any] = queue.Queue()
        self._closed = False
        self._busy = False
        now = clock()
        self._spawned_at = now
        self._idle_since = now
        self._last_heard: float | None = None

        ctx = get_context("spawn")
        mine, theirs = ctx.Pipe()
        stop: Event = ctx.Event()
        process: BaseProcess = ctx.Process(
            target=worker_entry,
            args=(theirs, stop),
            name="portev-sim-worker",
            daemon=True,
        )
        process.start()
        # Close the worker's pipe endpoint in the parent so pipe EOF fires cleanly
        # if the child crashes or exits.
        theirs.close()

        self._mine = mine
        self._stop_event = stop
        self._process = process
        self._reader = threading.Thread(
            target=self._read_loop,
            name=f"portev-worker-reader-{process.pid}",
            daemon=True,
        )
        self._reader.start()

    @property
    def pid(self) -> int | None:
        return self._process.pid

    @property
    def alive(self) -> bool:
        return not self._closed and self._process.is_alive()

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def idle_since(self) -> float:
        return self._idle_since

    @property
    def is_warm(self) -> bool:
        """True only while this worker has answered capabilities only and holds no run."""
        return bool(getattr(self, "_warm", False))

    def mark_busy(self) -> None:
        self._busy = True

    def mark_idle(self) -> None:
        self._busy = False
        self._idle_since = self._clock()

    def bind_to_run(self) -> None:
        """Mark this worker as bound to a simulation run; never return it to `_warm`."""
        self._warm = False

    def is_stalled(self, now: float | None = None) -> bool:
        """Whether the worker died or went silent longer than its deadline."""
        if not self._process.is_alive():
            return True
        current = self._clock() if now is None else now
        if self._last_heard is None:
            return (current - self._spawned_at) > self._first_reply_timeout_s
        return (current - self._last_heard) > self._heartbeat_timeout_s

    def worker_view(self, now: float | None = None) -> dict[str, Any]:
        """Status snapshot matching the `Worker` sub-object of `contracts/run.v1.json`."""
        current = self._clock() if now is None else now
        if self._last_heard is None:
            state = "starting"
            heartbeat_ms = None
        else:
            state = "busy" if self._busy else "idle"
            heartbeat_ms = max(0, int((current - self._last_heard) * 1000))
        return {
            "state": state,
            "pid": self._process.pid,
            "heartbeat_ms": heartbeat_ms,
        }

    def send(self, request: BaseModel) -> bool:
        """Send one contract request line to the worker. Returns False if pipe closed."""
        payload = line_of(request)
        with self._send_lock:
            if self._closed:
                return False
            try:
                self._mine.send(payload)
            except (BrokenPipeError, EOFError, OSError, ValueError):
                return False
        return True

    def next_reply(self, timeout_s: float) -> Any:
        """Wait up to ``timeout_s`` for the next non-heartbeat reply, ``EOF`` or ``TIMEOUT``."""
        try:
            return self._replies.get(timeout=timeout_s)
        except queue.Empty:
            return TIMEOUT

    def kill(self) -> None:
        """Forcibly terminate a stalled or broken worker and drain its pipe handles."""
        with self._send_lock:
            self._closed = True
            self._stop_event.set()
            if self._process.is_alive():
                self._process.kill()
            self._close_pipe()
        self._process.join(timeout=_SHUTDOWN_WAIT_S)
        self._replies.put(EOF)
        if threading.current_thread() is not self._reader:
            self._reader.join(timeout=_SHUTDOWN_WAIT_S)

    def close(self) -> None:
        """Ask the worker to shut down cleanly; kill it if it does not exit in time."""
        with self._send_lock:
            was_closed = self._closed
            if not was_closed:
                self._closed = True
                with contextlib.suppress(BrokenPipeError, EOFError, OSError, ValueError):
                    self._mine.send(
                        line_of(
                            WorkerShutdown(
                                request_id=f"S-{uuid.uuid4().hex[:8]}",
                                op="worker.shutdown",
                            )
                        )
                    )
                self._stop_event.set()
                self._close_pipe()
        self._process.join(timeout=_SHUTDOWN_WAIT_S)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(timeout=_SHUTDOWN_WAIT_S)
        self._replies.put(EOF)
        if threading.current_thread() is not self._reader:
            self._reader.join(timeout=_SHUTDOWN_WAIT_S)

    def _close_pipe(self) -> None:
        with contextlib.suppress(OSError):
            self._mine.close()

    def _read_loop(self) -> None:
        try:
            while not self._closed:
                if not self._mine.poll(_POLL_INTERVAL_S):
                    if not self._process.is_alive():
                        break
                    continue
                raw = self._mine.recv()
                self._last_heard = self._clock()
                try:
                    reply = reply_in(raw)
                except NotALine:
                    LOG.warning("ignoring malformed worker line from pid %s", self._process.pid)
                    continue
                if isinstance(reply, Heartbeat):
                    # Heartbeat timestamps are tracked monotonically in `_last_heard`
                    # so control/batch consumers only see substantive replies.
                    continue
                self._replies.put(reply)
        except (EOFError, OSError, BrokenPipeError, ValueError):
            pass
        finally:
            self._replies.put(EOF)


class WorkerPool:
    """Bounded pool of supervised worker processes keyed by the run they hold."""

    def __init__(
        self,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._lock = threading.Lock()
        self._by_run: dict[str, WorkerHandle] = {}
        self._warm: list[WorkerHandle] = []

    def _spawn(self, *, warm: bool = False) -> WorkerHandle:
        return WorkerHandle(
            first_reply_timeout_s=self._settings.worker_first_reply_timeout_s,
            heartbeat_timeout_s=self._settings.worker_heartbeat_timeout_s,
            clock=self._clock,
            warm=warm,
        )

    def _total_unlocked(self) -> int:
        return len(self._by_run) + len(self._warm)

    def acquire_for_run(self, run_id: str) -> tuple[WorkerHandle, bool]:
        """Return ``(handle, needs_load)`` for ``run_id``.

        Reuses a live worker already holding ``run_id`` when present; otherwise
        binds a clean unbound warm worker (from capabilities pre-warming) or
        spawns a new worker up to ``max_workers``. Because a worker process
        refuses ``run.load`` for a second run once it holds one, evicting an
        idle bound worker closes it outside the lock and spawns a fresh one.
        """
        stale: WorkerHandle | None = None
        evicted: WorkerHandle | None = None
        handle: WorkerHandle | None = None
        needs_load = True

        with self._lock:
            existing = self._by_run.get(run_id)
            if existing is not None:
                if existing.alive and not existing.is_stalled(self._clock()):
                    existing.mark_busy()
                    return existing, False
                stale = self._by_run.pop(run_id)

            for candidate in reversed(self._warm.copy()):
                if candidate.busy:
                    continue
                self._warm.remove(candidate)
                if candidate.alive and not candidate.is_stalled(self._clock()):
                    handle = candidate
                    break
                candidate.kill()

            if handle is None and self._total_unlocked() >= self._settings.max_workers:
                idle_runs = [
                    (item.idle_since, other_id)
                    for other_id, item in self._by_run.items()
                    if not item.busy
                ]
                if not idle_runs:
                    if stale is not None:
                        stale.kill()
                    raise PoolExhaustedError(
                        f"All {self._settings.max_workers} worker slots are currently busy."
                    )
                idle_runs.sort()
                _, victim_id = idle_runs[0]
                evicted = self._by_run.pop(victim_id)

            if handle is None:
                handle = self._spawn()
            if handle.is_warm:
                handle.bind_to_run()
            handle.mark_busy()
            self._by_run[run_id] = handle

        if stale is not None:
            stale.kill()
        if evicted is not None:
            evicted.close()
        return handle, needs_load

    def release(self, run_id: str, *, evict: bool = False, kill: bool = False) -> None:
        """Mark ``run_id``'s worker idle, or evict and terminate/close it outside the lock."""
        removed: WorkerHandle | None = None
        with self._lock:
            handle = self._by_run.get(run_id)
            if handle is None:
                return
            if evict or kill:
                removed = self._by_run.pop(run_id)
            else:
                handle.mark_idle()
        if removed is not None:
            if kill:
                removed.kill()
            else:
                removed.close()

    def reap(self) -> int:
        """Close idle workers past TTL and kill any stalled idle/warm workers."""
        now = self._clock()
        to_close: list[WorkerHandle] = []
        to_kill: list[WorkerHandle] = []
        with self._lock:
            for run_id in list(self._by_run):
                handle = self._by_run[run_id]
                if handle.busy:
                    continue
                if not handle.alive or handle.is_stalled(now):
                    to_kill.append(self._by_run.pop(run_id))
                elif (now - handle.idle_since) >= self._settings.worker_idle_ttl_s:
                    to_close.append(self._by_run.pop(run_id))

            kept_warm: list[WorkerHandle] = []
            for handle in self._warm:
                if handle.busy:
                    kept_warm.append(handle)
                elif not handle.alive or handle.is_stalled(now):
                    to_kill.append(handle)
                elif (now - handle.idle_since) >= self._settings.worker_idle_ttl_s:
                    to_close.append(handle)
                else:
                    kept_warm.append(handle)
            self._warm = kept_warm

        for handle in to_kill:
            handle.kill()
        for handle in to_close:
            handle.close()
        return len(to_kill) + len(to_close)

    def worker_info(self, run_id: str) -> dict[str, Any]:
        """Live worker status for ``GET /api/v1/runs/{run_id}``."""
        with self._lock:
            handle = self._by_run.get(run_id)
            if handle is None or not handle.alive:
                return {"state": "none", "pid": None, "heartbeat_ms": None}
            return handle.worker_view(self._clock())

    def ask_capabilities(self) -> CapabilitiesReply:
        """Retry a lost, read-only handshake once within its original deadline."""
        deadline = self._clock() + self._settings.worker_first_reply_timeout_s
        try:
            return self._probe(deadline)
        except _ProbeDisconnected:
            if self._clock() >= deadline:
                raise
            LOG.warning("Worker disconnected during capabilities probe, retrying once")
            return self._probe(deadline)

    def _probe(self, deadline: float) -> CapabilitiesReply:
        borrowed: WorkerHandle | None = None
        ephemeral = False
        with self._lock:
            for candidate in self._warm:
                if (
                    not candidate.busy
                    and candidate.alive
                    and not candidate.is_stalled(self._clock())
                ):
                    candidate.mark_busy()
                    borrowed = candidate
                    break
            if borrowed is None:
                borrowed = self._spawn()
                borrowed.mark_busy()
                if self._total_unlocked() < self._settings.max_workers:
                    self._warm.append(borrowed)
                else:
                    ephemeral = True

        req_id = f"CAP-{uuid.uuid4().hex[:8]}"
        try:
            if not borrowed.send(WorkerCapabilities(request_id=req_id, op="worker.capabilities")):
                raise _ProbeDisconnected("Worker pipe closed before answering capabilities.")
            while True:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    raise WorkerError("Timed out waiting for worker capabilities.")
                reply = borrowed.next_reply(min(remaining, _POLL_INTERVAL_S))
                if reply is TIMEOUT:
                    if borrowed.is_stalled(self._clock()):
                        raise WorkerError("Worker stalled before answering capabilities.")
                    continue
                if reply is EOF:
                    raise _ProbeDisconnected("Worker died before answering capabilities.")
                if isinstance(reply, CapabilitiesReply) and reply.request_id == req_id:
                    return reply
                if isinstance(reply, Refused) and reply.request_id == req_id:
                    raise WorkerError(f"Worker refused capabilities: {reply.message}")
        except Exception:
            if not ephemeral:
                with self._lock:
                    if borrowed in self._warm:
                        self._warm.remove(borrowed)
                ephemeral = True
            borrowed.kill()
            raise
        finally:
            if not ephemeral:
                borrowed.mark_idle()
            else:
                borrowed.close()

    def shutdown(self) -> None:
        """Stop all worker processes gracefully (with kill fallback)."""
        with self._lock:
            handles = [*self._by_run.values(), *self._warm]
            self._by_run.clear()
            self._warm.clear()
        for handle in handles:
            handle.close()


class CapabilitiesCache:
    """Thread-safe lazy cache of worker capabilities for capabilities and run-creation routes."""

    def __init__(self, pool: WorkerPool) -> None:
        self._pool = pool
        self._lock = threading.Lock()
        self._cached: Capabilities | None = None

    def get(self) -> Capabilities:
        if self._cached is not None:
            return self._cached
        with self._lock:
            if self._cached is None:
                self._cached = the_capabilities(self._pool.ask_capabilities())
            return self._cached

    def policy_version(self, policy_name: str) -> str | None:
        """Return the version of ``policy_name`` if supported, else ``None``."""
        for policy in self.get().policies:
            if policy.name == policy_name:
                return policy.version
        return None
