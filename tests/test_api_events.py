"""End-to-end event pipeline tests: replay endpoints, WS reconnect, LISTEN/NOTIFY & slow drops."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Client
from sqlalchemy import URL, Engine, create_engine, insert, select, update
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect as ws_connect

import portev.persistence.models  # noqa: F401
from portev.contracts import parse_ws_frame
from portev.persistence import migrate
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.runtime import SimEvent, SimRun
from tests.support.api import app_on

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
WAIT_S = 30.0


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """Migrated PostgreSQL database loaded once with the workspace dataset."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as conn:
        load_pack(conn, read_pack(DATASET))
    yield engine
    engine.dispose()


def _dsn(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _headers(client: TestClient) -> dict[str, str]:
    opened = client.post("/api/v1/session", json={})
    assert opened.status_code == 200
    return {"x-csrf-token": opened.json()["csrf_token"]}


def _poll_until(
    fn: Callable[[], Any], *, predicate: Callable[[Any], bool], timeout_s: float = WAIT_S
) -> Any:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = fn()
        if predicate(last):
            return last
        time.sleep(0.02)
    raise AssertionError(f"timed out after {timeout_s}s; last value: {last!r}")


def _wait_job(client: Any, job_id: str) -> dict[str, Any]:
    return _poll_until(
        lambda: client.get(f"/api/v1/jobs/{job_id}").json(),
        predicate=lambda data: data["status"] in ("completed", "failed", "cancelled"),
    )


def _db_events(engine: Engine, run_id: str) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(select(SimEvent).where(SimEvent.run_id == run_id).order_by(SimEvent.seq))
            .mappings()
            .all()
        )
    return [
        {
            "seq": row["seq"],
            "t": row["sim_time_min"],
            "type": row["type"],
            "entity": row["entity_id"],
            "payload": row["payload"],
        }
        for row in rows
    ]


class _StallSlowSend:
    """ASGI wrapper stalling outbound WebSocket frames for tagged slow clients."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "websocket" or not any(
            key.lower() == b"x-test-slow" for key, _ in scope.get("headers", ())
        ):
            await self.app(scope, receive, send)
            return

        sent_frames = 0

        async def _stalled_send(message: Any) -> None:
            nonlocal sent_frames
            if message["type"] == "websocket.send":
                sent_frames += 1
                # Forward hello (1) and initial snapshot (2), then block on stats (3) so
                # outbound backpressure overflows the client's bounded Hub queue.
                if sent_frames >= 3:
                    await asyncio.get_running_loop().create_future()
            await send(message)

        await self.app(scope, receive, _stalled_send)


@contextmanager
def _live_server(app: FastAPI, *, wrapper: Any = None) -> Iterator[tuple[str, str]]:
    """Serve ``app`` on a free local TCP port with real uvicorn HTTP/WebSocket transport."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    config = uvicorn.Config(
        wrapper(app) if wrapper is not None else app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name=f"uvicorn-test-{port}", daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15.0
        while not server.started:
            if not thread.is_alive():
                raise RuntimeError("uvicorn test server exited before starting")
            if time.monotonic() > deadline:
                raise TimeoutError("uvicorn test server failed to start in time")
            time.sleep(0.02)
        yield f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}/ws"
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)


def test_replay_endpoints_paginate_events_and_seek_snapshots(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        assert client.get("/api/v1/runs/R-NONE/events").status_code == 404
        assert client.get("/api/v1/runs/R-NONE/snapshots").status_code == 404

        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "rolling_heuristic", "seed": 61},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        adv = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert _wait_job(client, adv.json()["job_id"])["status"] == "completed"

        # Paginate all events in chunks of 25 and compare against PostgreSQL.
        collected: list[dict[str, Any]] = []
        cursor = 0
        while True:
            page = client.get(f"/api/v1/runs/{run_id}/events?after_seq={cursor}&limit=25").json()
            assert page["run_id"] == run_id and page["after_seq"] == cursor
            if not page["events"]:
                break
            collected.extend(page["events"])
            cursor = page["events"][-1]["seq"]

        expected = _db_events(store, run_id)
        assert collected == expected

        # Latest, exact snapshot_seq, and at_min seeking.
        latest = client.get(f"/api/v1/runs/{run_id}/snapshots")
        assert latest.status_code == 200
        assert latest.json()["last_event_seq"] == expected[-1]["seq"]

        first = client.get(f"/api/v1/runs/{run_id}/snapshots?snapshot_seq=1")
        assert first.status_code == 200 and first.json()["snapshot_seq"] == 1

        mid = client.get(f"/api/v1/runs/{run_id}/snapshots?at_min=150.0")
        assert mid.status_code == 200
        mid_data = mid.json()
        assert mid_data["sim_time_min"] <= 150.0
        # Replay from mid snapshot + trailing events recovers the suffix cleanly.
        tail = client.get(
            f"/api/v1/runs/{run_id}/events?after_seq={mid_data['last_event_seq']}&limit=2000"
        ).json()["events"]
        assert mid_data["last_event_seq"] + len(tail) == len(expected)

        assert client.get(f"/api/v1/runs/{run_id}/snapshots?snapshot_seq=9999").status_code == 404


def test_ws_subscribe_catchup_and_reconnect_without_losing_events(store: Engine) -> None:
    # Set long fallback poll interval so live pushes during advance prove LISTEN/NOTIFY works.
    app = app_on(
        _dsn(store),
        max_workers=2,
        job_poll_interval_s=0.05,
        ws_poll_interval_s=30.0,
        ws_batch_limit=40,
    )
    with TestClient(app) as client:
        assert app.state.event_hub.running
        headers = _headers(client)

        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 67},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        received_events: list[dict[str, Any]] = []
        with client.websocket_connect("/ws") as ws1:
            hello = parse_ws_frame(ws1.receive_json())
            assert hello.type == "hello"

            # Error frame for unknown run without disconnecting.
            ws1.send_json({"op": "subscribe", "run_id": "R-NONE"})
            err = parse_ws_frame(ws1.receive_json())
            assert err.type == "error" and err.code == "not_found"

            # Subscribe BEFORE advancing the run.
            ws1.send_json({"op": "subscribe", "run_id": run_id, "after_seq": 0})
            snap_frame = parse_ws_frame(ws1.receive_json())
            assert snap_frame.type == "snapshot" and snap_frame.run_id == run_id
            snap_seq = snap_frame.last_seq
            stats_frame = parse_ws_frame(ws1.receive_json())
            assert stats_frame.type == "stats" and stats_frame.last_seq == snap_seq

            # Trigger full advance while client 1 streams live events, then disconnect mid-run.
            adv = client.post(
                f"/api/v1/runs/{run_id}/advance",
                json={"to_min": 480.0},
                headers=headers,
            )
            adv_job_id = adv.json()["job_id"]

            while len(received_events) < 35:
                frame = parse_ws_frame(ws1.receive_json())
                if frame.type == "events":
                    assert frame.first_seq == frame.events[0].seq
                    received_events.extend(ev.model_dump() for ev in frame.events)

        client1_last_seq = received_events[-1]["seq"]

        # Reconnect a second WebSocket while run finishes; gap-fill + live push lose zero events.
        with client.websocket_connect("/ws") as ws2:
            assert parse_ws_frame(ws2.receive_json()).type == "hello"
            ws2.send_json({"op": "subscribe", "run_id": run_id, "after_seq": client1_last_seq})
            while True:
                frame = parse_ws_frame(ws2.receive_json())
                if frame.type == "events":
                    received_events.extend(ev.model_dump() for ev in frame.events)
                elif (
                    frame.type == "stats"
                    and frame.status == "finished"
                    and received_events
                    and received_events[-1]["seq"] == frame.last_seq
                ):
                    break
            ws2.send_json({"op": "unsubscribe", "run_id": run_id})

        assert _wait_job(client, adv_job_id)["status"] == "completed"
        expected = [ev for ev in _db_events(store, run_id) if ev["seq"] > snap_seq]
        assert [ev["seq"] for ev in received_events] == [ev["seq"] for ev in expected]
        assert received_events == expected


def test_ws_periodic_poll_catches_missed_notify(store: Engine) -> None:
    app = app_on(
        _dsn(store),
        max_workers=2,
        job_poll_interval_s=0.05,
        ws_poll_interval_s=0.1,
    )
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "rolling_heuristic", "seed": 73},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "hello"
            ws.send_json({"op": "subscribe", "run_id": run_id, "after_seq": 0})
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            stats = ws.receive_json()
            assert stats["type"] == "stats"
            next_seq = stats["last_seq"] + 1

            # Write directly to sim_event without issuing pg_notify to exercise periodic fallback.
            with store.begin() as conn:
                conn.execute(
                    insert(SimEvent).values(
                        run_id=run_id,
                        seq=next_seq,
                        sim_time_min=1.0,
                        type="run.paused",
                        entity_type="run",
                        entity_id=run_id,
                        payload={
                            "run_id": run_id,
                            "sim_time_min": 1.0,
                            "outcome": None,
                            "speed": 1.0,
                        },
                        source="worker",
                    )
                )
                conn.execute(update(SimRun).where(SimRun.run_id == run_id).values(sim_time_min=1.0))

            pushed = _poll_until(
                lambda: ws.receive_json(),
                predicate=lambda f: f["type"] == "events",
                timeout_s=5.0,
            )
            assert [ev["seq"] for ev in pushed["events"]] == [next_seq]


def test_slow_client_is_disconnected_without_affecting_simulation(store: Engine) -> None:
    app = app_on(
        _dsn(store),
        max_workers=2,
        job_poll_interval_s=0.05,
        ws_client_queue_size=3,
        ws_poll_interval_s=0.1,
        ws_batch_limit=500,
    )
    with (
        _live_server(app, wrapper=_StallSlowSend) as (http_url, ws_url),
        Client(base_url=http_url) as client,
    ):
        opened = client.post("/api/v1/session", json={})
        assert opened.status_code == 200
        headers = {"x-csrf-token": opened.json()["csrf_token"]}

        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 79},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        with (
            ws_connect(ws_url, open_timeout=5.0, additional_headers={"x-test-slow": "1"}) as slow,
            ws_connect(ws_url, open_timeout=5.0) as fast,
        ):
            assert json.loads(slow.recv(timeout=5.0))["type"] == "hello"
            assert json.loads(fast.recv(timeout=5.0))["type"] == "hello"

            # Fast client subscribes from snapshot (after_seq=0) and drains frames cleanly.
            fast.send(json.dumps({"op": "subscribe", "run_id": run_id, "after_seq": 0}))
            snap = json.loads(fast.recv(timeout=5.0))
            assert snap["type"] == "snapshot"
            snap_seq = snap["last_seq"]
            assert json.loads(fast.recv(timeout=5.0))["type"] == "stats"

            # Slow client receives snapshot then blocks on send; subsequent simulation commits
            # fill its bounded queue (maxsize=3) and drop only the slow client with 1008.
            slow.send(json.dumps({"op": "subscribe", "run_id": run_id, "after_seq": 0}))
            assert json.loads(slow.recv(timeout=5.0))["type"] == "snapshot"

            fast_events: list[dict[str, Any]] = []
            fast_errors: list[BaseException] = []

            def _drain_fast() -> None:
                try:
                    while True:
                        frame = json.loads(fast.recv(timeout=10.0))
                        if frame["type"] == "events":
                            fast_events.extend(frame["events"])
                        elif (
                            frame["type"] == "stats"
                            and frame["status"] == "finished"
                            and fast_events
                            and fast_events[-1]["seq"] == frame["last_seq"]
                        ):
                            return
                except BaseException as exc:  # pragma: no cover - surfaced in main thread
                    fast_errors.append(exc)

            reader = threading.Thread(target=_drain_fast, daemon=True)
            reader.start()

            for target_min in (60.0, 120.0, 480.0):
                if client.get(f"/api/v1/runs/{run_id}").json()["status"] == "finished":
                    break
                adv = client.post(
                    f"/api/v1/runs/{run_id}/advance",
                    json={"to_min": target_min},
                    headers=headers,
                )
                assert adv.status_code == 202, (target_min, adv.status_code, adv.text)
                assert _wait_job(client, adv.json()["job_id"])["status"] == "completed"

            reader.join(timeout=10.0)
            assert not reader.is_alive() and not fast_errors

            with pytest.raises(ConnectionClosed) as closed:
                while True:
                    slow.recv(timeout=5.0)
            assert closed.value.rcvd is not None and closed.value.rcvd.code == 1008

            expected = [ev for ev in _db_events(store, run_id) if ev["seq"] > snap_seq]
            assert fast_events == expected

        done_run = client.get(f"/api/v1/runs/{run_id}").json()
        assert (done_run["status"], done_run["outcome"]) == ("finished", "completed")
        _poll_until(
            lambda: app.state.event_hub.subscriber_count(run_id),
            predicate=lambda n: n == 0,
            timeout_s=5.0,
        )
