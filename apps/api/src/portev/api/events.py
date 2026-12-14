"""WebSocket event hub backed by PostgreSQL LISTEN/NOTIFY and periodic fallback polling.

Bounded per-client queue fan-out and slow-client disconnection semantics are ported
from PortDB (``优秀开源项目/PortDB/backend/portdb/api.py``): every subscriber owns
a bounded ``asyncio.Queue`` and is immediately dropped whenever its queue fills,
so a stalled client never slows down simulation persistence or other subscribers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import anyio
import psycopg
from sqlalchemy import Engine

from portev.api.settings import Settings
from portev.persistence import batches
from portev.persistence import events as persistence_events

LOG = logging.getLogger("portev.api")

_LISTEN_SLICE_S = 0.2
_RECONNECT_WAIT_S = 0.5
_STOP_JOIN_S = 5.0


def _stats_key(stats: dict[str, Any]) -> tuple[Any, ...]:
    return (
        stats["status"],
        stats["outcome"],
        stats["sim_time_min"],
        stats["last_seq"],
        stats["running"],
        stats["revision"],
    )


class Subscriber:
    """One connected WebSocket client with its bounded outbound queue and per-run cursors."""

    def __init__(
        self,
        *,
        queue_size: int,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
        self.loop = loop
        self.drop_event = asyncio.Event()
        self.dropped = False
        self.sent_seq: dict[str, int] = {}
        self.last_stats: dict[str, tuple[Any, ...]] = {}
        self.catching_up: set[str] = set()
        self.pending_live: dict[str, int] = {}

    def enqueue(self, frame: dict[str, Any]) -> bool:
        """Push one frame without blocking; mark as dropped on ``QueueFull``."""
        if self.dropped:
            return False
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            self.dropped = True
            self.drop_event.set()
            return False
        return True


class EventHub:
    """Broadcasts committed run events to WebSocket subscribers via LISTEN/NOTIFY + polling."""

    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._clock = clock
        self._lock = threading.Lock()
        self._by_run: dict[str, set[Subscriber]] = {}
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the PostgreSQL LISTEN/NOTIFY and periodic catchup background thread."""
        if self._thread is not None:
            raise RuntimeError("the event hub listener is started already")
        self._stopped.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._listen_loop, name="portev-events", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the listener thread cleanly on application shutdown."""
        self._stopped.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_STOP_JOIN_S)
            self._thread = None

    def wake(self) -> None:
        """Ask the background listener to poll subscribed runs right away."""
        self._wake.set()

    def subscriber_count(self, run_id: str | None = None) -> int:
        with self._lock:
            if run_id is not None:
                return len(self._by_run.get(run_id, ()))
            unique: set[Subscriber] = set()
            for group in self._by_run.values():
                unique.update(group)
            return len(unique)

    def _subscribed_runs(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._by_run.keys())

    def _subscribers_for(self, run_id: str) -> list[Subscriber]:
        with self._lock:
            return list(self._by_run.get(run_id, ()))

    def _register(self, sub: Subscriber, run_id: str, after_seq: int) -> None:
        with self._lock:
            self._by_run.setdefault(run_id, set()).add(sub)
        sub.sent_seq[run_id] = after_seq
        sub.catching_up.add(run_id)
        sub.pending_live.pop(run_id, None)

    def unsubscribe(self, sub: Subscriber, run_id: str) -> None:
        with self._lock:
            group = self._by_run.get(run_id)
            if group is not None:
                group.discard(sub)
                if not group:
                    self._by_run.pop(run_id, None)
        sub.sent_seq.pop(run_id, None)
        sub.last_stats.pop(run_id, None)
        sub.catching_up.discard(run_id)
        sub.pending_live.pop(run_id, None)

    def disconnect(self, sub: Subscriber) -> None:
        with self._lock:
            for run_id in list(self._by_run):
                group = self._by_run[run_id]
                group.discard(sub)
                if not group:
                    self._by_run.pop(run_id, None)
        sub.sent_seq.clear()
        sub.last_stats.clear()
        sub.catching_up.clear()
        sub.pending_live.clear()

    def _read_catchup(
        self, run_id: str, after_seq: int
    ) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]]] | None:
        with self._engine.connect() as conn:
            stats = persistence_events.run_stats(conn, run_id)
            if stats is None:
                return None
            snap = persistence_events.snapshot_at(conn, run_id) if after_seq == 0 else None
            tail_after = snap["last_event_seq"] if snap is not None else after_seq
            events = persistence_events.events_after(conn, run_id, tail_after)
            return stats, snap, events

    async def subscribe(self, sub: Subscriber, run_id: str, after_seq: int = 0) -> None:
        """Register ``sub`` first, then deliver snapshot (if ``after_seq == 0``) and catchup."""
        if sub.dropped:
            return
        # Subscribe BEFORE reading DB so concurrent NOTIFY pushes during catchup
        # are buffered in `pending_live` and never missed across the boundary.
        self._register(sub, run_id, after_seq)
        found = await anyio.to_thread.run_sync(self._read_catchup, run_id, after_seq)
        if found is None:
            self.unsubscribe(sub, run_id)
            if not sub.enqueue(
                {"type": "error", "code": "not_found", "message": f"There is no run {run_id!r}."}
            ):
                self.disconnect(sub)
            return

        if sub.dropped or run_id not in sub.sent_seq:
            return

        stats, snap, events = found
        if snap is not None:
            snap_frame = {
                "type": "snapshot",
                "run_id": snap["run_id"],
                "snapshot_seq": snap["snapshot_seq"],
                "sim_time_min": snap["sim_time_min"],
                "last_seq": snap["last_event_seq"],
                "state": snap["state"],
            }
            if not sub.enqueue(snap_frame):
                self.disconnect(sub)
                return
            sub.sent_seq[run_id] = max(sub.sent_seq[run_id], snap["last_event_seq"])

        if not self._enqueue_event_chunks(sub, run_id, events):
            return

        if not sub.enqueue({"type": "stats", **stats}):
            self.disconnect(sub)
            return
        sub.last_stats[run_id] = _stats_key(stats)

        sub.catching_up.discard(run_id)
        pending_seq = sub.pending_live.pop(run_id, 0)
        if pending_seq > sub.sent_seq.get(run_id, 0):
            # Events arrived on NOTIFY while DB catchup was running; pull delta now.
            delta = await anyio.to_thread.run_sync(
                self._read_run_delta, run_id, sub.sent_seq[run_id]
            )
            if delta is not None:
                delta_stats, delta_events = delta
                self._deliver_to_client(sub, run_id, delta_events, delta_stats)

    def _enqueue_event_chunks(
        self, sub: Subscriber, run_id: str, events: list[dict[str, Any]]
    ) -> bool:
        limit = self._settings.ws_batch_limit
        for idx in range(0, len(events), limit):
            chunk = events[idx : idx + limit]
            frame = {
                "type": "events",
                "run_id": run_id,
                "first_seq": chunk[0]["seq"],
                "events": chunk,
            }
            if not sub.enqueue(frame):
                self.disconnect(sub)
                return False
            sub.sent_seq[run_id] = chunk[-1]["seq"]
        return True

    def _read_run_delta(
        self, run_id: str, after_seq: int
    ) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        with self._engine.connect() as conn:
            stats = persistence_events.run_stats(conn, run_id)
            if stats is None:
                return None
            events = persistence_events.events_after(conn, run_id, after_seq)
            return stats, events

    def _deliver_to_client(
        self,
        sub: Subscriber,
        run_id: str,
        events: list[dict[str, Any]],
        stats: dict[str, Any],
    ) -> None:
        if sub.dropped or run_id not in sub.sent_seq:
            return
        if run_id in sub.catching_up:
            sub.pending_live[run_id] = max(sub.pending_live.get(run_id, 0), stats["last_seq"])
            return
        cursor = sub.sent_seq[run_id]
        fresh = [item for item in events if item["seq"] > cursor]
        if fresh and not self._enqueue_event_chunks(sub, run_id, fresh):
            return
        key = _stats_key(stats)
        if (fresh or sub.last_stats.get(run_id) != key) and not sub.enqueue(
            {"type": "stats", **stats}
        ):
            self.disconnect(sub)
            return
        sub.last_stats[run_id] = key

    def _dispatch_run_update(
        self,
        subs: list[Subscriber],
        run_id: str,
        events: list[dict[str, Any]],
        stats: dict[str, Any],
    ) -> None:
        for sub in subs:
            self._deliver_to_client(sub, run_id, events, stats)

    def _flush_dirty(self, dirty_runs: set[str]) -> None:
        for run_id in list(dirty_runs):
            subs = self._subscribers_for(run_id)
            if not subs:
                dirty_runs.discard(run_id)
                continue
            # Query from the lowest cursor among subscribers on this run.
            cursors = [sub.sent_seq.get(run_id, 0) for sub in subs if not sub.dropped]
            if not cursors:
                dirty_runs.discard(run_id)
                continue
            delta = self._read_run_delta(run_id, min(cursors))
            dirty_runs.discard(run_id)
            if delta is None:
                continue
            stats, events = delta
            by_loop: dict[asyncio.AbstractEventLoop, list[Subscriber]] = {}
            for sub in subs:
                if not sub.dropped and not sub.loop.is_closed():
                    by_loop.setdefault(sub.loop, []).append(sub)
            for loop, group in by_loop.items():
                try:
                    loop.call_soon_threadsafe(
                        self._dispatch_run_update, group, run_id, events, stats
                    )
                except RuntimeError:
                    # Event loop closed concurrently during shutdown.
                    continue

    def _listen_loop(self) -> None:
        dsn = self._settings.database_url.replace("postgresql+psycopg://", "postgresql://")
        while not self._stopped.is_set():
            try:
                with psycopg.connect(dsn, autocommit=True) as conn:
                    conn.execute(f"LISTEN {batches.CHANNEL}")
                    dirty_runs: set[str] = set(self._subscribed_runs())
                    last_poll = self._clock()
                    while not self._stopped.is_set():
                        wait_s = min(self._settings.ws_poll_interval_s, _LISTEN_SLICE_S)
                        for notify in conn.notifies(timeout=wait_s):
                            try:
                                payload = json.loads(notify.payload)
                                run_id = payload.get("run_id")
                            except (ValueError, TypeError):
                                continue
                            if isinstance(run_id, str) and self.subscriber_count(run_id) > 0:
                                dirty_runs.add(run_id)
                        now = self._clock()
                        if (
                            self._wake.is_set()
                            or (now - last_poll) >= self._settings.ws_poll_interval_s
                        ):
                            self._wake.clear()
                            dirty_runs.update(self._subscribed_runs())
                            last_poll = now
                        if dirty_runs:
                            self._flush_dirty(dirty_runs)
            except (psycopg.Error, OSError):
                if not self._stopped.is_set():
                    LOG.warning("LISTEN connection interrupted; reconnecting", exc_info=True)
                    self._stopped.wait(_RECONNECT_WAIT_S)
            except Exception:
                if not self._stopped.is_set():
                    LOG.exception("event hub loop failed; retrying")
                    self._stopped.wait(_RECONNECT_WAIT_S)
