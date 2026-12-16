"""End-to-end API tests with real PostgreSQL and real spawned worker processes."""

from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, func, select, update

import portev.persistence.models  # noqa: F401
from portev.api.scheduler import JobLoop
from portev.api.workers import EOF, TIMEOUT, PoolExhaustedError
from portev.contracts import Batch, Refused, RunRequest
from portev.persistence import jobs, migrate
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.runtime import SimEvent, SimJob, SimRun, SimSnapshot
from tests.support.api import app_on, error_of, settings

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
WAIT_S = 30.0


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """Migrated database loaded once with the workspace scenario pack."""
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


def _wait_job(client: TestClient, job_id: str, *, timeout_s: float = WAIT_S) -> dict[str, Any]:
    return _poll_until(
        lambda: client.get(f"/api/v1/jobs/{job_id}").json(),
        predicate=lambda data: data["status"] in ("completed", "failed", "cancelled"),
        timeout_s=timeout_s,
    )


def _wait_command(client: TestClient, command_id: str) -> dict[str, Any]:
    return _poll_until(
        lambda: client.get(f"/api/v1/commands/{command_id}").json(),
        predicate=lambda data: data["status"] in ("acknowledged", "rejected", "failed"),
    )


def _norm_events(engine: Engine, run_id: str) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        rows = (
            conn.execute(select(SimEvent).where(SimEvent.run_id == run_id).order_by(SimEvent.seq))
            .mappings()
            .all()
        )
    out: list[tuple[Any, ...]] = []
    for row in rows:
        entity = "<RUN>" if row["entity_id"] == run_id else row["entity_id"]
        payload = {k: ("<RUN>" if k == "run_id" else v) for k, v in row["payload"].items()}
        out.append((row["seq"], row["sim_time_min"], row["type"], entity, payload))
    return out


def test_capabilities_validation_and_not_found_contracts(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        caps1 = client.get("/api/v1/capabilities")
        caps2 = client.get("/api/v1/capabilities")
        assert caps1.status_code == 200 and caps1.json() == caps2.json()
        policy_names = {p["name"] for p in caps1.json()["policies"]}
        assert {"fcfs_baseline", "rolling_heuristic"} <= policy_names

        headers = _headers(client)

        bad_policy = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "no_such_policy", "seed": 1},
            headers=headers,
        )
        assert bad_policy.status_code == 422
        assert error_of(bad_policy)["code"] == "validation_error"

        bad_scenario = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S-NOPE", "policy": "fcfs_baseline", "seed": 1},
            headers=headers,
        )
        assert bad_scenario.status_code == 404

        bad_cfg = client.post(
            "/api/v1/runs",
            json={
                "scenario_id": "S003",
                "policy": "fcfs_baseline",
                "config_version_id": "CFG-NOPE",
                "seed": 1,
            },
            headers=headers,
        )
        assert bad_cfg.status_code == 404

        for method, path in (
            ("GET", "/api/v1/runs/R-NONE"),
            ("GET", "/api/v1/jobs/J-NONE"),
            ("POST", "/api/v1/runs/R-NONE/advance"),
            ("POST", "/api/v1/runs/R-NONE/snapshot"),
            ("POST", "/api/v1/jobs/J-NONE/retry"),
        ):
            resp = client.request(method, path, headers=headers if method == "POST" else None)
            assert resp.status_code == 404


def test_kill_worker_mid_run_marks_worker_died_and_retry_matches_uninterrupted(
    store: Engine,
) -> None:
    # Use a stress scenario (S030) with rolling_heuristic so full-shift advance keeps
    # running long enough across many decision points to kill its child deterministically.
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)

        # Uninterrupted reference run.
        ref_ask = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 17},
            headers=headers,
        )
        assert ref_ask.status_code == 202
        ref_run = ref_ask.json()["run_id"]
        assert _wait_job(client, ref_ask.json()["job_id"])["status"] == "completed"

        ref_adv = client.post(
            f"/api/v1/runs/{ref_run}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert ref_adv.status_code == 202
        ref_adv_job = _wait_job(client, ref_adv.json()["job_id"])
        assert ref_adv_job["status"] == "completed"
        assert ref_adv_job["batches"] > 8  # proves real backpressure batch.ack round trips

        # Second identical run, interrupted by killing its worker OS process mid-advance.
        part_ask = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 17},
            headers=headers,
        )
        assert part_ask.status_code == 202
        part_run = part_ask.json()["run_id"]
        assert _wait_job(client, part_ask.json()["job_id"])["status"] == "completed"

        part_adv = client.post(
            f"/api/v1/runs/{part_run}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert part_adv.status_code == 202
        part_job_id = part_adv.json()["job_id"]

        # Wait until at least one batch is kept and the child worker PID is active.
        def _running_state() -> tuple[dict[str, Any], dict[str, Any]]:
            return (
                client.get(f"/api/v1/jobs/{part_job_id}").json(),
                client.get(f"/api/v1/runs/{part_run}").json(),
            )

        _job_mid, run_mid = _poll_until(
            _running_state,
            predicate=lambda pair: (
                pair[0]["status"] == "running"
                and pair[0]["batches"] >= 1
                and pair[1]["worker"]["pid"] is not None
            ),
        )
        pid = run_mid["worker"]["pid"]
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))

        died_job = _wait_job(client, part_job_id)
        assert died_job["status"] == "failed"
        assert died_job["error"]["code"] == "worker_died"
        assert died_job["can_retry"] is True
        run_after_death = client.get(f"/api/v1/runs/{part_run}").json()
        assert run_after_death["worker"]["state"] == "none"
        assert run_after_death["running"] is False

        # Retry resumes from the latest committed snapshot and reproduces all events verbatim.
        retried = client.post(f"/api/v1/jobs/{part_job_id}/retry", headers=headers)
        assert retried.status_code == 202
        finished_job = _wait_job(client, part_job_id)
        assert finished_job["status"] == "completed"
        assert finished_job["attempts"] == 2

        done_run = client.get(f"/api/v1/runs/{part_run}").json()
        assert (done_run["status"], done_run["outcome"], done_run["running"]) == (
            "finished",
            "completed",
            False,
        )

    assert _norm_events(store, part_run) == _norm_events(store, ref_run)


def test_cancel_command_takes_effect_at_next_decision_point_and_ends_run(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 29},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        adv = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        adv_job_id = adv.json()["job_id"]
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{adv_job_id}").json(),
            predicate=lambda j: j["status"] == "running" and j["batches"] >= 1,
        )

        # Send run.cancel with a deliberate stale revision (any_revision=True).
        cmd_resp = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={"command_id": "CMD-CANCEL-1", "expected_revision": 999, "action": "run.cancel"},
            headers=headers,
        )
        assert cmd_resp.status_code == 201
        receipt = _wait_command(client, "CMD-CANCEL-1")
        assert receipt["status"] == "acknowledged"
        assert receipt["revision"] == 1

        adv_done = _wait_job(client, adv_job_id)
        assert adv_done["status"] == "cancelled"
        ctrl_id = jobs.id_for("CMD-CANCEL-1")
        ctrl_done = _wait_job(client, ctrl_id)
        assert ctrl_done["status"] == "completed"

        ended = client.get(f"/api/v1/runs/{run_id}").json()
        assert (ended["status"], ended["outcome"], ended["running"]) == (
            "cancelled",
            "cancelled",
            False,
        )
        assert ended["sim_time_min"] < 480.0

        # Ended run refuses further advances, snapshots, and retries with 409.
        for path in (
            f"/api/v1/runs/{run_id}/advance",
            f"/api/v1/runs/{run_id}/snapshot",
            f"/api/v1/jobs/{ctrl_id}/retry",
        ):
            conflict = client.post(path, headers=headers)
            assert conflict.status_code == 409
            assert error_of(conflict)["code"] == "conflict"


def test_timeout_snapshot_disturbance_inject_and_startup_abandon(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "rolling_heuristic", "seed": 41},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        start_job_id = asked.json()["job_id"]
        assert _wait_job(client, start_job_id)["status"] == "completed"

        # Snapshot adds a SimSnapshot row without advancing time.
        with store.connect() as conn:
            snaps_before = conn.execute(
                select(func.count()).select_from(SimSnapshot).where(SimSnapshot.run_id == run_id)
            ).scalar_one()
        snap_resp = client.post(f"/api/v1/runs/{run_id}/snapshot", headers=headers)
        assert snap_resp.status_code == 202
        assert _wait_job(client, snap_resp.json()["job_id"])["status"] == "completed"
        with store.connect() as conn:
            snaps_after = conn.execute(
                select(func.count()).select_from(SimSnapshot).where(SimSnapshot.run_id == run_id)
            ).scalar_one()
        assert snaps_after == snaps_before + 1

        # Completed jobs cannot be retried.
        cant_retry = client.post(f"/api/v1/jobs/{start_job_id}/retry", headers=headers)
        assert cant_retry.status_code == 409

        # Invalid disturbance payload is rejected by the command handler.
        bad_cmd = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-BAD-INJ",
                "expected_revision": 0,
                "action": "disturbance.inject",
                "args": {"wrong": True},
            },
            headers=headers,
        )
        assert bad_cmd.status_code == 201
        assert _wait_command(client, "CMD-BAD-INJ")["status"] == "rejected"

        # Valid disturbance.inject queues run.inject and writes disturbance.injected event.
        good_cmd = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-GOOD-INJ",
                "expected_revision": 0,
                "action": "disturbance.inject",
                "args": {
                    "event_id": "D-API-1",
                    "event_type": "charger_outage",
                    "start_min": 25.0,
                    "duration_min": 60.0,
                    "target_id": "S003-C01",
                    "magnitude": 1.0,
                    "unit": "charger_count",
                },
            },
            headers=headers,
        )
        assert good_cmd.status_code == 201
        assert _wait_command(client, "CMD-GOOD-INJ")["revision"] == 1
        assert _wait_job(client, jobs.id_for("CMD-GOOD-INJ"))["status"] == "completed"
        with store.connect() as conn:
            inj_events = conn.execute(
                select(SimEvent.type).where(
                    SimEvent.run_id == run_id, SimEvent.type == "disturbance.injected"
                )
            ).all()
        assert len(inj_events) == 1

        # Timeout failure: tiny time_limit_s fails job as timeout and can_retry=True.
        timed_resp = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 480.0, "time_limit_s": 1e-6},
            headers=headers,
        )
        assert timed_resp.status_code == 202
        timed_job = _wait_job(client, timed_resp.json()["job_id"])
        assert timed_job["status"] == "failed"
        assert timed_job["error"]["code"] == "timeout"
        assert timed_job["can_retry"] is True

        # Retry the timed-out job once to confirm retry works for timeout failures too.
        retry_timed = client.post(f"/api/v1/jobs/{timed_job['job_id']}/retry", headers=headers)
        assert retry_timed.status_code == 202
        assert _wait_job(client, timed_job["job_id"])["attempts"] == 2

    # Simulate an orphaned `running` job on startup; JobLoop.start() abandons it cleanly.
    with store.begin() as conn:
        orphan = jobs.enqueue(conn, run_id=run_id, op="run.advance", args={"to_min": 480.0})
        conn.execute(
            update(SimJob)
            .where(SimJob.job_id == orphan.job_id)
            .values(status="running", attempts=1)
        )
        conn.execute(update(SimRun).where(SimRun.run_id == run_id).values(running=True))

    restarted = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(restarted) as client:
        headers = _headers(client)
        # Orphaned jobs are abandoned on the scheduler's first tick, which now runs
        # after startup so a fresh, not yet migrated database does not crash the API.
        abandoned = _poll_until(
            lambda: client.get(f"/api/v1/jobs/{orphan.job_id}").json(),
            predicate=lambda job: job["status"] != "running",
        )
        assert abandoned["status"] == "failed"
        assert abandoned["error"]["code"] == "abandoned"
        assert abandoned["can_retry"] is True
        assert client.get(f"/api/v1/runs/{run_id}").json()["running"] is False

        resumed = client.post(f"/api/v1/jobs/{orphan.job_id}/retry", headers=headers)
        assert resumed.status_code == 202
        assert _wait_job(client, orphan.job_id)["status"] == "completed"


def test_scheduler_error_refusal_not_kept_and_mid_advance_inject(store: Engine) -> None:
    # Real process mid-advance disturbance injection on S030.
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S030", "policy": "rolling_heuristic", "seed": 53},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        adv = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        adv_job_id = adv.json()["job_id"]
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{adv_job_id}").json(),
            predicate=lambda j: j["status"] == "running" and j["batches"] >= 1,
        )

        inj = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-MID-INJ",
                "expected_revision": 0,
                "action": "disturbance.inject",
                "args": {
                    "event_id": "D-MID-1",
                    "event_type": "charger_outage",
                    "start_min": 250.0,
                    "duration_min": 30.0,
                    "target_id": "S030-C01",
                    "magnitude": 1.0,
                    "unit": "charger_count",
                },
            },
            headers=headers,
        )
        assert inj.status_code == 201
        assert _wait_command(client, "CMD-MID-INJ")["status"] == "acknowledged"
        assert _wait_job(client, jobs.id_for("CMD-MID-INJ"))["status"] == "completed"
        assert _wait_job(client, adv_job_id)["status"] == "completed"

    # Unit checks of JobLoop error/refusal/not_kept branches against real DB rows.
    class _StubHandle:
        def __init__(self, *, send_ok: list[bool] | None = None, replies: list[Any] | None = None):
            self.sent: list[Any] = []
            self._send_ok = list(send_ok or [])
            self._replies = list(replies or [])
            self.stalled = False

        def send(self, req: Any) -> bool:
            self.sent.append(req)
            if self._send_ok:
                return self._send_ok.pop(0)
            return True

        def next_reply(self, _timeout: float) -> Any:
            if self._replies:
                return self._replies.pop(0)
            return TIMEOUT

        def is_stalled(self) -> bool:
            return self.stalled

    class _StubPool:
        def __init__(self, acquire_fn: Callable[[str], tuple[Any, bool]]) -> None:
            self._acquire = acquire_fn
            self.released: list[tuple[str, bool, bool]] = []

        def acquire_for_run(self, run_id: str) -> tuple[Any, bool]:
            return self._acquire(run_id)

        def release(self, run_id: str, *, evict: bool = False, kill: bool = False) -> None:
            self.released.append((run_id, evict, kill))

        def reap(self) -> int:
            return 0

        def shutdown(self) -> None:
            return None

    def _enqueue_running(op: str, args: dict[str, Any] | None = None) -> jobs.Claimed:
        with store.begin() as conn:
            queued = jobs.enqueue(conn, run_id=run_id, op=op, args=args or {})
            conn.execute(
                update(SimJob)
                .where(SimJob.job_id == queued.job_id)
                .values(status="running", attempts=1)
            )
            return jobs.Claimed(queued.job_id, run_id, op, args or {}, None, 1)

    cfg = settings(job_poll_interval_s=0.05)

    # 1. PoolExhaustedError -> worker_died.
    loop_ex = JobLoop(
        store,
        cfg,
        _StubPool(lambda _r: (_ for _ in ()).throw(PoolExhaustedError("busy"))),  # type: ignore[arg-type]
    )
    c1 = _enqueue_running("run.snapshot")
    loop_ex._execute_job(c1)
    with store.connect() as conn:
        assert jobs.job(conn, c1.job_id)["failure"] == "worker_died"  # type: ignore[index]

    # 2. Run missing during _build_load -> refused.
    loop_missing = JobLoop(store, cfg, _StubPool(lambda _r: (_StubHandle(), True)))  # type: ignore[arg-type]
    missing_job = jobs.Claimed("J-NOPE", "R-NOPE", "run.start", {}, None, 1)
    loop_missing._execute_job(missing_job)

    # 3. Pipe closed on RunLoad and on primary request -> worker_died.
    for send_ok in ([False], [True, False]):
        c_pipe = _enqueue_running("run.snapshot")
        h_pipe = _StubHandle(send_ok=send_ok)
        loop_pipe = JobLoop(store, cfg, _StubPool(lambda _r, h=h_pipe: (h, True)))  # type: ignore[arg-type]
        loop_pipe._execute_job(c_pipe)
        with store.connect() as conn:
            assert jobs.job(conn, c_pipe.job_id)["failure"] == "worker_died"  # type: ignore[index]

    # 4. Stalled TIMEOUT and unexpected EOF -> worker_died.
    for reply in (TIMEOUT, EOF):
        c_dead = _enqueue_running("run.snapshot")
        h_dead = _StubHandle(replies=[reply])
        h_dead.stalled = reply is TIMEOUT
        loop_dead = JobLoop(store, cfg, _StubPool(lambda _r, h=h_dead: (h, False)))  # type: ignore[arg-type]
        loop_dead._execute_job(c_dead)
        with store.connect() as conn:
            assert jobs.job(conn, c_dead.job_id)["failure"] == "worker_died"  # type: ignore[index]

    # 5. Refused RunLoad and Refused primary request -> refused.
    c_refl = _enqueue_running("run.snapshot")
    h_refl = _StubHandle(
        replies=[
            Refused(
                kind="refused",
                request_id=f"L-{c_refl.job_id}",
                run_id=run_id,
                code="bad_request",
                message="bad load",
            )
        ]
    )
    loop_refl = JobLoop(store, cfg, _StubPool(lambda _r: (h_refl, True)))  # type: ignore[arg-type]
    loop_refl._execute_job(c_refl)
    with store.connect() as conn:
        assert jobs.job(conn, c_refl.job_id)["failure"] == "refused"  # type: ignore[index]

    c_refp = _enqueue_running("run.cancel")
    h_refp = _StubHandle(
        replies=[
            Refused(
                kind="refused",
                request_id=f"J-{c_refp.job_id}",
                run_id=run_id,
                code="run_ended",
                message="ended",
            )
        ]
    )
    loop_refp = JobLoop(store, cfg, _StubPool(lambda _r: (h_refp, False)))  # type: ignore[arg-type]
    loop_refp._execute_job(c_refp)
    with store.connect() as conn:
        assert jobs.job(conn, c_refp.job_id)["failure"] == "refused"  # type: ignore[index]

    # 6. BatchRefused during keep -> not_kept.
    c_bad = _enqueue_running("run.snapshot")
    bad_batch = Batch(
        kind="batch",
        request_id=f"J-{c_bad.job_id}",
        run_id=run_id,
        final=True,
        stop="decision_point",
        decision_point=None,
        sim_time_min=480.0,
        outcome=None,
        first_seq=1,
        last_seq=1,
        events=[],
        decisions=[],
        vehicles=[],
        tasks=[],
        reservations=[],
        state={},
    )
    h_bad = _StubHandle(replies=[bad_batch])
    loop_bad = JobLoop(store, cfg, _StubPool(lambda _r: (h_bad, False)))  # type: ignore[arg-type]
    loop_bad._execute_job(c_bad)
    with store.connect() as conn:
        assert jobs.job(conn, c_bad.job_id)["failure"] == "not_kept"  # type: ignore[index]


def test_list_runs_orders_newest_first_and_applies_filters(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        r1 = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S001", "policy": "fcfs_baseline", "seed": 11},
            headers=headers,
        ).json()
        _wait_job(client, r1["job_id"])

        r2 = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S002", "policy": "rolling_heuristic", "seed": 12},
            headers=headers,
        ).json()
        _wait_job(client, r2["job_id"])

        listed = client.get("/api/v1/runs?limit=10")
        assert listed.status_code == 200
        ids = [item["run_id"] for item in listed.json()]
        assert r1["run_id"] in ids and r2["run_id"] in ids
        assert ids.index(r2["run_id"]) < ids.index(r1["run_id"])

        by_scenario = client.get(
            "/api/v1/runs?scenario_id=S002&policy=rolling_heuristic&status=running"
        )
        assert by_scenario.status_code == 200
        filtered_ids = [item["run_id"] for item in by_scenario.json()]
        assert r2["run_id"] in filtered_ids
        assert r1["run_id"] not in filtered_ids


def test_capabilities_prewarm_and_pool_eviction_over_max_workers(store: Engine) -> None:
    """Starting more runs than max_workers after capabilities pre-warm never fails run.load."""
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        # Populate the warm pool with a capabilities-only worker first.
        caps = client.get("/api/v1/capabilities")
        assert caps.status_code == 200

        run_ids: list[str] = []
        for idx in range(4):
            asked = client.post(
                "/api/v1/runs",
                json={"scenario_id": "S001", "policy": "rolling_heuristic", "seed": 100 + idx},
                headers=headers,
            )
            assert asked.status_code == 202
            run_id = asked.json()["run_id"]
            job = _wait_job(client, asked.json()["job_id"])
            assert job["status"] == "completed", job
            assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "running"
            run_ids.append(run_id)
        assert len(set(run_ids)) == 4

        # When run.start fails, _fail_job marks a created run failed so it never sticks.
        with store.begin() as conn:
            from portev.persistence import runs as runs_mod

            asked_fail = runs_mod.ask(
                conn,
                RunRequest(scenario_id="S001", policy="rolling_heuristic", seed=999),
                policy_version="1.0.0",
                code_fingerprint="0" * 64,
            )
            conn.execute(
                update(SimJob)
                .where(SimJob.job_id == asked_fail.job_id)
                .values(status="running", attempts=1)
            )
        loop = JobLoop(store, settings(job_poll_interval_s=0.05), app.state.worker_pool)
        loop._fail_job(asked_fail.job_id, "refused", "simulated start failure")
        assert client.get(f"/api/v1/runs/{asked_fail.run_id}").json()["status"] == "failed"
