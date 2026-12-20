"""Unit tests for the run/job/capabilities routes, OpenAPI schema, API purity, and worker pool."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from portev.api.events import EventHub, Subscriber
from portev.api.workers import (
    EOF,
    TIMEOUT,
    CapabilitiesCache,
    PoolExhaustedError,
    WorkerError,
    WorkerHandle,
    WorkerPool,
)
from portev.contracts import (
    CapabilitiesReply,
    Heartbeat,
    Refused,
    WorkerCapabilities,
)
from portev.contracts.generated.worker_reply_v1 import Limits, Policy
from portev.worker.identity import MAX_UNACKNOWLEDGED, code_fingerprint
from portev.worker.protocol import line_of
from tests.support.api import error_of, make_app, request, settings

ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN_IN_API = (
    "portev.sim",
    "portev.dispatch",
    "portev.domain",
    "portev.worker.serve",
    "portev.worker.session",
    "portev.worker.projection",
    "portev.worker.identity",
)


class _Clock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


class _FakePipe:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = False
        self.fail_send = False

    def poll(self, _timeout: float) -> bool:
        return False

    def recv(self) -> str:
        raise EOFError

    def send(self, line: str) -> None:
        if self.fail_send:
            raise BrokenPipeError("broken")
        self.sent.append(line)

    def close(self) -> None:
        self.closed = True


class _FakeProcess:
    def __init__(self, pid: int = 12345, alive: bool = True) -> None:
        self.pid = pid
        self._alive = alive
        self.killed = False

    def is_alive(self) -> bool:
        return self._alive

    def kill(self) -> None:
        self.killed = True
        self._alive = False

    def join(self, timeout: float | None = None) -> None:
        return None


def _fake_handle(
    clock: _Clock,
    *,
    pid: int = 1001,
    alive: bool = True,
    first_reply_timeout_s: float = 10.0,
    heartbeat_timeout_s: float = 5.0,
) -> tuple[WorkerHandle, _FakePipe, _FakeProcess]:
    handle = object.__new__(WorkerHandle)
    pipe = _FakePipe()
    proc = _FakeProcess(pid=pid, alive=alive)
    handle._clock = clock
    handle._first_reply_timeout_s = first_reply_timeout_s
    handle._heartbeat_timeout_s = heartbeat_timeout_s
    handle._send_lock = __import__("threading").Lock()
    handle._replies = __import__("queue").Queue()
    handle._closed = False
    handle._busy = False
    handle._spawned_at = clock.now
    handle._idle_since = clock.now
    handle._last_heard = None
    handle._mine = pipe  # type: ignore[assignment]
    handle._stop_event = __import__("threading").Event()
    handle._process = proc  # type: ignore[assignment]
    handle._reader = __import__("threading").current_thread()
    return handle, pipe, proc


def _sample_caps_reply(request_id: str = "Q1") -> CapabilitiesReply:
    return CapabilitiesReply(
        kind="capabilities",
        request_id=request_id,
        policies=[Policy(name="fcfs_baseline", version="1.0.0")],
        state_format="portev.sim-state.v1",
        max_unacknowledged_batches=MAX_UNACKNOWLEDGED,
        limits=Limits(vehicles=20, chargers=12, tasks=80, shift_length_min=480.0),
        code_fingerprint=code_fingerprint(),
    )


def test_api_imports_no_simulation_or_worker_internals() -> None:
    code = (
        "import sys\n"
        "from portev.api import app, runs, scheduler, workers\n"
        f"bad = sorted(name for name in sys.modules if name.startswith({FORBIDDEN_IN_API!r}))\n"
        "print(bad)\n"
    )
    clean_env = {
        k: v for k, v in os.environ.items() if not k.startswith(("COVERAGE_", "COV_CORE_"))
    }
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=clean_env,
        timeout=60,
        cwd=ROOT,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_openapi_documents_run_job_and_capabilities_routes() -> None:
    paths = make_app().openapi()["paths"]

    assert paths["/api/v1/capabilities"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/Capabilities"}
    for route, req_ref in (
        ("/api/v1/runs", "#/components/schemas/RunRequest"),
        ("/api/v1/runs/{run_id}/advance", "#/components/schemas/AdvanceRequest"),
    ):
        post_op = paths[route]["post"]
        assert post_op["requestBody"]["content"]["application/json"]["schema"] == {"$ref": req_ref}
        assert post_op["responses"]["202"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/Accepted"
        }
    for route in ("/api/v1/runs/{run_id}/snapshot", "/api/v1/jobs/{job_id}/retry"):
        assert paths[route]["post"]["responses"]["202"]["content"]["application/json"][
            "schema"
        ] == {"$ref": "#/components/schemas/Accepted"}
    assert paths["/api/v1/runs/{run_id}"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/Run"}
    assert paths["/api/v1/jobs/{job_id}"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/portev__contracts__generated__job_v1__Job"}
    assert paths["/api/v1/runs/{run_id}/events"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"] == {"$ref": "#/components/schemas/EventPage"}
    assert paths["/api/v1/runs/{run_id}/snapshots"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"] == {"$ref": "#/components/schemas/Snapshot"}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/runs", {"scenario_id": "S003", "policy": "fcfs_baseline", "seed": 1}),
        ("/api/v1/runs/R1/advance", {}),
        ("/api/v1/runs/R1/snapshot", None),
        ("/api/v1/jobs/J1/retry", None),
    ],
)
def test_write_routes_require_session(path: str, body: dict[str, Any] | None) -> None:
    response = request(make_app(), "POST", path, json=body)
    assert response.status_code == 401
    assert error_of(response)["code"] == "session_required"


@pytest.mark.parametrize(
    ("path", "body", "fields"),
    [
        ("/api/v1/runs", {"policy": "fcfs_baseline", "seed": 1}, ["scenario_id"]),
        ("/api/v1/runs", {"scenario_id": "S003", "policy": "BAD-NAME", "seed": 1}, ["policy"]),
        ("/api/v1/runs", {"scenario_id": "S003", "policy": "fcfs_baseline", "seed": -1}, ["seed"]),
        ("/api/v1/runs/R1/advance", {"to_min": -1.0}, ["to_min"]),
        ("/api/v1/runs/R1/advance", {"time_limit_s": 0.0}, ["time_limit_s"]),
    ],
)
def test_invalid_bodies_fail_validation_before_db(
    path: str, body: dict[str, Any], fields: list[str]
) -> None:
    app = make_app()
    opened = request(app, "POST", "/api/v1/session", json={})
    response = request(
        app,
        "POST",
        path,
        json=body,
        cookies=opened.cookies,
        headers={"x-csrf-token": opened.json()["csrf_token"]},
    )
    assert response.status_code == 422
    err = error_of(response)
    assert err["code"] == "validation_error"
    assert sorted(d["field"] for d in err["details"]) == fields


def test_worker_handle_stall_heartbeat_view_send_and_close() -> None:
    clock = _Clock(100.0)
    h, pipe, _proc = _fake_handle(
        clock, pid=2002, first_reply_timeout_s=10.0, heartbeat_timeout_s=5.0
    )
    assert h.pid == 2002
    assert h.worker_view() == {"state": "starting", "pid": 2002, "heartbeat_ms": None}
    assert not h.is_stalled()

    clock.now = 111.0
    assert h.is_stalled()

    # After hearing a reply or heartbeat, heartbeat timeout applies.
    h._last_heard = 110.5
    clock.now = 112.0
    assert not h.is_stalled()
    assert h.worker_view() == {"state": "idle", "pid": 2002, "heartbeat_ms": 1500}
    h.mark_busy()
    assert h.busy and h.worker_view() == {"state": "busy", "pid": 2002, "heartbeat_ms": 1500}
    clock.now = 116.0
    assert h.is_stalled()

    assert h.next_reply(0.01) is TIMEOUT
    assert h.send(WorkerCapabilities(request_id="Q1", op="worker.capabilities")) is True
    pipe.fail_send = True
    assert h.send(WorkerCapabilities(request_id="Q2", op="worker.capabilities")) is False

    h.close()
    assert not h.alive and pipe.closed
    assert h.next_reply(0.1) is EOF
    assert h.send(WorkerCapabilities(request_id="Q3", op="worker.capabilities")) is False


def test_worker_pool_reuse_evict_reap_exhaustion_and_capabilities_cache() -> None:
    clock = _Clock(10.0)
    cfg = settings(
        max_workers=2,
        worker_idle_ttl_s=20.0,
        worker_first_reply_timeout_s=5.0,
        worker_heartbeat_timeout_s=4.0,
    )
    pool = WorkerPool(cfg, clock=clock)
    assert pool.worker_info("R-MISSING") == {"state": "none", "pid": None, "heartbeat_ms": None}

    spawned: list[tuple[WorkerHandle, _FakePipe, _FakeProcess]] = []

    def _spawn() -> WorkerHandle:
        item, pipe, proc = _fake_handle(
            clock,
            pid=3000 + len(spawned),
            first_reply_timeout_s=cfg.worker_first_reply_timeout_s,
            heartbeat_timeout_s=cfg.worker_heartbeat_timeout_s,
        )
        item._last_heard = clock.now
        spawned.append((item, pipe, proc))
        return item

    pool._spawn = _spawn  # type: ignore[method-assign]

    h1, needs_load = pool.acquire_for_run("R1")
    assert needs_load is True
    assert pool.worker_info("R1")["state"] == "busy"
    pool.release("R1")
    assert pool.worker_info("R1")["state"] == "idle"
    assert pool.acquire_for_run("R1") == (h1, False)

    h2, _ = pool.acquire_for_run("R2")
    with pytest.raises(PoolExhaustedError):
        pool.acquire_for_run("R3")

    # Release R1 idle; acquiring R3 evicts and closes R1's bound worker and spawns a fresh one.
    pool.release("R1")
    h3, needs_load3 = pool.acquire_for_run("R3")
    assert h3 is not h1 and needs_load3 is True
    assert spawned[0][1].closed
    assert len(spawned) == 3
    pool.release("R2")
    pool.release("R3")

    # Mark R2 stalled and advance clock past idle TTL for R3.
    h2._last_heard = 0.0
    clock.now = 35.0
    assert pool.reap() == 2
    assert spawned[1][2].killed
    assert spawned[2][1].closed

    # Warm worker via capabilities cache + error paths.
    def _spawn_caps() -> WorkerHandle:
        item = _spawn()
        req = _sample_caps_reply()
        # Wait until send() writes request_id, then answer synchronously via patched send.
        orig_send = item.send

        def _answering_send(message: Any) -> bool:
            ok = orig_send(message)
            if ok and getattr(message, "op", None) == "worker.capabilities":
                item._replies.put(req.model_copy(update={"request_id": message.request_id}))
            return ok

        item.send = _answering_send  # type: ignore[method-assign]
        return item

    pool._spawn = _spawn_caps  # type: ignore[method-assign]
    cache = CapabilitiesCache(pool)
    caps = cache.get()
    assert cache.get() is caps
    assert cache.policy_version("fcfs_baseline") == "1.0.0"
    assert cache.policy_version("unknown") is None

    # Refused capabilities raises WorkerError and cleans up warm worker.
    pool.shutdown()

    def _spawn_refused() -> WorkerHandle:
        item = _spawn()
        orig_send = item.send

        def _refusing_send(message: Any) -> bool:
            ok = orig_send(message)
            item._replies.put(
                Refused(
                    kind="refused",
                    request_id=message.request_id,
                    run_id=None,
                    code="bad_request",
                    message="no caps",
                )
            )
            return ok

        item.send = _refusing_send  # type: ignore[method-assign]
        return item

    pool._spawn = _spawn_refused  # type: ignore[method-assign]
    with pytest.raises(WorkerError, match="refused capabilities"):
        pool.ask_capabilities()

    # Ephemeral worker when pool is full, plus EOF and timeout paths in ask_capabilities.
    pool.shutdown()
    busy1, _ = pool.acquire_for_run("R-BUSY-1")
    busy2, _ = pool.acquire_for_run("R-BUSY-2")
    assert busy1.busy and busy2.busy

    def _spawn_eof() -> WorkerHandle:
        item = _spawn()
        orig_send = item.send

        def _eof_send(message: Any) -> bool:
            ok = orig_send(message)
            item._replies.put(EOF)
            return ok

        item.send = _eof_send  # type: ignore[method-assign]
        return item

    pool._spawn = _spawn_eof  # type: ignore[method-assign]
    with pytest.raises(WorkerError, match="died before answering capabilities"):
        pool.ask_capabilities()

    def _spawn_closed_pipe() -> WorkerHandle:
        item = _spawn()
        item._closed = True
        return item

    pool._spawn = _spawn_closed_pipe  # type: ignore[method-assign]
    with pytest.raises(WorkerError, match="pipe closed"):
        pool.ask_capabilities()

    def _spawn_timeout() -> WorkerHandle:
        item = _spawn()
        orig_next = item.next_reply

        def _ticking_next(timeout_s: float) -> Any:
            clock.now += 0.02
            return orig_next(timeout_s)

        item.next_reply = _ticking_next  # type: ignore[method-assign]
        return item

    pool._spawn = _spawn_timeout  # type: ignore[method-assign]
    pool._settings = settings(
        max_workers=2,
        worker_idle_ttl_s=20.0,
        worker_first_reply_timeout_s=0.01,
        worker_heartbeat_timeout_s=4.0,
    )
    with pytest.raises(WorkerError, match="Timed out waiting for worker capabilities"):
        pool.ask_capabilities()

    # EOF on a read-only capability probe is retried exactly once. Refusals and
    # business operations are never replayed. The new worker must answer for itself.
    attempts = []

    def _flaky_probe() -> WorkerHandle:
        attempts.append(1)
        return _spawn_eof() if len(attempts) == 1 else _spawn_caps()

    pool._settings = cfg
    pool._spawn = _flaky_probe  # type: ignore[method-assign]
    assert CapabilitiesCache(pool).policy_version("fcfs_baseline") == "1.0.0"
    assert len(attempts) == 2

    # Release with kill=True and reap warm worker branches.
    pool.release("R-BUSY-1", kill=True)
    pool.release("R-BUSY-2")
    assert pool.worker_info("R-BUSY-1")["state"] == "none"

    warm = _spawn()
    warm._idle_since = clock.now - 100.0
    pool._warm.append(warm)
    assert pool.reap() >= 1

    stalled_warm = _spawn()
    stalled_warm._last_heard = 0.0
    pool._warm.append(stalled_warm)
    assert pool.reap() == 1
    pool.shutdown()


def test_heartbeat_and_malformed_line_handling_in_reader_loop() -> None:
    clock = _Clock(50.0)
    h, pipe, _proc = _fake_handle(clock)
    lines = iter(
        [
            "not-json",
            line_of(Heartbeat(kind="heartbeat", request_id=None, at_ms=50000)),
        ]
    )

    def _poll(_timeout: float | None = 0.0) -> bool:
        return True

    def _recv() -> str:
        clock.now += 1.0
        try:
            return next(lines)
        except StopIteration as stop:
            raise EOFError from stop

    pipe.poll = _poll  # type: ignore[method-assign]
    pipe.recv = _recv  # type: ignore[method-assign]
    h._read_loop()
    assert h._last_heard == 52.0
    assert h.next_reply(0.1) is EOF


@pytest.mark.parametrize(
    "query",
    [
        "/api/v1/runs/R1/events?after_seq=-1",
        "/api/v1/runs/R1/events?limit=0",
        "/api/v1/runs?limit=0",
        "/api/v1/runs/R1/events?limit=2001",
        "/api/v1/runs/R1/snapshots?at_min=-1",
        "/api/v1/runs/R1/snapshots?snapshot_seq=0",
        "/api/v1/runs/R1/snapshots?at_min=10&snapshot_seq=1",
    ],
)
def test_replay_routes_validate_query_parameters_before_db(query: str) -> None:
    response = request(make_app(), "GET", query)
    assert response.status_code == 422
    assert error_of(response)["code"] == "validation_error"


def test_websocket_rejects_invalid_command_shape_without_dropping_session() -> None:
    app = make_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        assert socket.receive_json() == {"type": "hello", "protocol": "events-v1"}
        socket.send_json({"op": "bogus"})
        err = socket.receive_json()
        assert err["type"] == "error" and err["code"] == "bad_request"
        socket.send_json({"op": "ping"})
        assert socket.receive_json() == {"type": "pong"}


def test_event_hub_subscriber_bounds_dedup_and_catching_up_buffer() -> None:
    async def _run() -> None:
        loop = asyncio.get_running_loop()
        hub = EventHub(
            engine=None,  # type: ignore[arg-type]
            settings=settings(ws_client_queue_size=2, ws_batch_limit=2),
        )
        sub = Subscriber(queue_size=2, loop=loop)
        hub._register(sub, "R1", after_seq=0)
        assert hub.subscriber_count() == 1
        assert hub.subscriber_count("R1") == 1

        stats = {
            "run_id": "R1",
            "status": "running",
            "outcome": None,
            "sim_time_min": 5.0,
            "last_seq": 3,
            "running": True,
            "revision": 0,
        }
        ev = {
            "seq": 2,
            "t": 1.0,
            "type": "run.started",
            "entity": "R1",
            "payload": {"run_id": "R1"},
        }
        # While catching_up, live deliveries only record pending_live sequence.
        hub._deliver_to_client(sub, "R1", [ev], stats)
        assert sub.pending_live["R1"] == 3 and sub.queue.empty()

        # Once catchup ends, only seq > sent_seq are queued and identical stats suppressed.
        sub.catching_up.discard("R1")
        sub.sent_seq["R1"] = 1
        hub._deliver_to_client(sub, "R1", [{**ev, "seq": 1}, ev], stats)
        # Enqueued 1 events frame + 1 stats frame (fills queue_size=2 cleanly).
        assert sub.queue.qsize() == 2 and sub.sent_seq["R1"] == 2
        # Identical stats with no fresh events sends nothing.
        hub._deliver_to_client(sub, "R1", [ev], stats)
        assert not sub.dropped

        # Pushing one more events frame overflows bounded queue and drops subscriber.
        hub._deliver_to_client(
            sub,
            "R1",
            [{**ev, "seq": 3}],
            {**stats, "last_seq": 4},
        )
        assert sub.dropped and sub.drop_event.is_set()
        assert hub.subscriber_count("R1") == 0

        # Unsubscribe and disconnect paths on fresh subscriber.
        sub2 = Subscriber(queue_size=4, loop=loop)
        hub._register(sub2, "R2", after_seq=0)
        hub.unsubscribe(sub2, "R2")
        assert hub.subscriber_count("R2") == 0
        hub._register(sub2, "R3", after_seq=0)
        hub.disconnect(sub2)
        assert hub.subscriber_count() == 0

    asyncio.run(_run())


def test_run_cannot_take_over_a_busy_warm_worker() -> None:
    clock = _Clock(50.0)
    pool = WorkerPool(settings(max_workers=1), clock=clock)
    warm, _, _ = _fake_handle(clock, pid=4500)
    warm.mark_busy()
    pool._warm.append(warm)
    with pytest.raises(PoolExhaustedError):
        pool.acquire_for_run("busy")
    assert pool._warm == [warm] and warm.alive
    warm.mark_idle()
    assert pool.acquire_for_run("after") == (warm, True)
    pool.shutdown()
