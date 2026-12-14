"""End-to-end verification of disturbances, observation receipts, and snapshot resume locks."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, func, select

import portev.persistence.models  # noqa: F401
from portev.contracts import RunRequest
from portev.dispatch import make
from portev.eval.summary import evaluate
from portev.persistence import batches, jobs, migrate, receipts, runs
from portev.persistence.decision import ObservationReceipt
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.runtime import SimEvent, TaskState, VehicleState
from portev.sim import DisturbanceType, FleetWorld, SimEngine, SimScenario
from portev.worker.session import HeldRun
from tests.support.api import app_on
from tests.support.fleet_run import the_scenarios
from tests.support.scenarios import contract_of, read_tables
from tests.support.worker import Ticks

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
WAIT_S = 30.0
FINGERPRINT = "a" * 64


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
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


def _poll(fn: Callable[[], Any], pred: Callable[[Any], bool], timeout_s: float = WAIT_S) -> Any:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = fn()
        if pred(last):
            return last
        time.sleep(0.02)
    raise AssertionError(f"timed out after {timeout_s}s; last={last!r}")


def _wait_job(client: TestClient, job_id: str) -> dict[str, Any]:
    return _poll(
        lambda: client.get(f"/api/v1/jobs/{job_id}").json(),
        lambda data: data["status"] in ("completed", "failed", "cancelled"),
    )


def _wait_cmd(client: TestClient, command_id: str) -> dict[str, Any]:
    return _poll(
        lambda: client.get(f"/api/v1/commands/{command_id}").json(),
        lambda data: data["status"] in ("acknowledged", "rejected", "failed"),
    )


def test_all_120_disturbances_with_rolling_heuristic_and_kpi(
    tables: dict[str, list[dict[str, str]]],
) -> None:
    """All 120 single disturbances execute cleanly under rolling_heuristic and eval read_off."""
    scenarios: list[SimScenario] = the_scenarios(tables)
    counts = {kind.value: 0 for kind in DisturbanceType}
    for scenario in scenarios:
        base_task_count = len(scenario.tasks)
        for disturbance in scenario.disturbances:
            world = FleetWorld(scenario)
            engine = SimEngine.load(
                scenario,
                world,
                make("rolling_heuristic"),
                run_id=f"EVAL-{disturbance.event_id}",
                seed=scenario.seed,
            )
            first = engine.step_to()
            injected = list(engine.inject(disturbance))
            events = list(first.events) + injected
            while not engine.outcome:
                events.extend(engine.step_to().events)

            kinds = {e.type for e in events}
            assert {"disturbance.injected", "disturbance.applied", "disturbance.expired"} <= kinds
            evaluation = evaluate(
                scenario,
                events,
                run_id=f"EVAL-{disturbance.event_id}",
                policy="rolling_heuristic",
                seed=scenario.seed,
            )
            assert evaluation.summary.reserve_violations == 0
            if disturbance.event_type is DisturbanceType.URGENT_TASK_SURGE:
                expected = base_task_count + round(disturbance.magnitude)
                assert len(evaluation.tasks) == expected
            else:
                assert len(evaluation.tasks) == base_task_count
            assert evaluation.summary.completed_tasks + evaluation.summary.unassigned_tasks <= len(
                evaluation.tasks
            )
            counts[disturbance.event_type.value] += 1

    assert counts == {
        "charger_outage": 30,
        "travel_time_surge": 30,
        "urgent_task_surge": 30,
        "vehicle_delay": 30,
    }


def test_observation_receipts_ledger_and_batch_atomic_write(store: Engine) -> None:
    """``persistence.receipts`` writes atomically inside ``batches.keep`` and supports queries."""
    tables = read_tables()
    raw_s003 = contract_of("S003", tables)
    with store.begin() as conn:
        created = runs.ask(
            conn,
            RunRequest(scenario_id="S003", policy="rolling_heuristic", seed=20261212),
            policy_version="1.0.0",
            code_fingerprint=FINGERPRINT,
        )
        run_id = created.run_id
        assert receipts.write_receipts(conn, run_id, ()) == 0
        held = HeldRun(
            run_id=run_id,
            scenario=raw_s003,
            policy="rolling_heuristic",
            config=None,
            seed=20261212,
            state=None,
            clock=Ticks(),
        )
        step = held.step(None)
        batches.keep(conn, held.batch_of_step("Q1", step))
        ev, rec = held.observe(
            {
                "source": "ledger_test",
                "event_id": "OBS-1",
                "entity_type": "vehicle",
                "entity_id": "S003-V01",
                "field": "initial_soc_pct",
                "value": None,
                "fault_type": "missing_soc",
            }
        )
        b_obs = held.batch("Q2", events=ev, stop="observed", final=True, receipts=(rec,))
        batches.keep(conn, b_obs)

        found = receipts.find_by_source_event(conn, run_id, "ledger_test", "OBS-1")
        assert len(found) == 1
        assert (found[0]["entity_id"], found[0]["outcome"]) == ("S003-V01", "quarantined")
        listed = receipts.list_for_run(conn, run_id)
        assert len(listed) == 1
        assert receipts.list_for_run(conn, run_id, after_receipt_id=listed[0]["receipt_id"]) == []


def test_api_observation_ingest_all_four_faults_recovery_and_dedup(store: Engine) -> None:
    """All 4 fault types, recovery, stale drops, and dedup flow through /commands and ledger."""
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "rolling_heuristic", "seed": 20261212},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        # Invalid args are rejected without enqueueing a worker job or writing receipts.
        rev = 0
        for cid, bad_args in (
            ("CMD-OBS-BAD-1", {"source": "", "event_id": "E1"}),
            (
                "CMD-OBS-BAD-2",
                {
                    "source": "tel",
                    "event_id": "E2",
                    "entity_type": "crane",
                    "entity_id": "X1",
                    "field": "soc",
                },
            ),
            (
                "CMD-OBS-BAD-3",
                {
                    "source": "tel",
                    "event_id": "E3",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V01",
                    "field": "soc_pct",
                    "observed_at_min": True,
                },
            ),
            (
                "CMD-OBS-BAD-4",
                {
                    "source": "tel",
                    "event_id": "E4",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V01",
                    "field": "soc_pct",
                    "sequence": -1,
                },
            ),
        ):
            r_bad = client.post(
                f"/api/v1/runs/{run_id}/commands",
                json={
                    "command_id": cid,
                    "expected_revision": rev,
                    "action": "observation.ingest",
                    "args": bad_args,
                },
                headers=headers,
            )
            assert r_bad.status_code == 201
            assert _wait_cmd(client, cid)["status"] == "rejected"

        # 1) missing_soc + 2) soc_outlier + 3) stale_charger_status + 4) duplicate_task
        #    plus valid recovery & out-of-order telemetry.
        with store.connect() as conn:
            v1_soc = conn.execute(
                select(VehicleState.soc_pct).where(
                    VehicleState.run_id == run_id, VehicleState.vehicle_id == "S003-V02"
                )
            ).scalar_one()

        cases: list[tuple[str, dict[str, Any], str]] = [
            (
                "CMD-Q-MISS",
                {
                    "source": "quality_case",
                    "event_id": "S003-Q101",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V01",
                    "field_name": "initial_soc_pct",
                    "value": None,
                    "fault_type": "missing_soc",
                    "case_id": "S003-Q101",
                },
                "quarantined",
            ),
            (
                "CMD-Q-OUT",
                {
                    "source": "quality_case",
                    "event_id": "S003-Q201",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V02",
                    "field": "initial_soc_pct",
                    "value": "-25.0",
                    "fault_type": "soc_outlier",
                    "case_id": "S003-Q201",
                    "injected_value": "-25.0",
                },
                "quarantined",
            ),
            (
                "CMD-Q-CH",
                {
                    "source": "quality_case",
                    "event_id": "S003-Q301",
                    "entity_type": "charger",
                    "entity_id": "S003-C01",
                    "field": "status_timestamp_min",
                    "value": 12.0,
                    "fault_type": "stale_charger_status",
                    "case_id": "S003-Q301",
                    "injected_value": "12.0",
                },
                "stale",
            ),
            (
                "CMD-Q-DUP",
                {
                    "source": "quality_case",
                    "event_id": "S003-Q401",
                    "entity_type": "task",
                    "entity_id": "S003-T001",
                    "field": "task_id",
                    "value": "S003-T001",
                    "fault_type": "duplicate_task",
                    "case_id": "S003-Q401",
                    "injected_value": "S003-T001",
                },
                "duplicate",
            ),
            (
                "CMD-OBS-REC",
                {
                    "source": "telemetry",
                    "event_id": "TEL-V02-1",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V02",
                    "field": "soc_pct",
                    "value": v1_soc + 1.0,
                    "observed_at_min": 1.0,
                    "sequence": 10,
                },
                "applied",
            ),
            (
                "CMD-OBS-STALE",
                {
                    "source": "telemetry",
                    "event_id": "TEL-V02-OLD",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V02",
                    "field": "soc_pct",
                    "value": v1_soc - 1.0,
                    "observed_at_min": 0.5,
                    "sequence": 9,
                },
                "stale",
            ),
        ]
        for cid, args, expected_outcome in cases:
            resp = client.post(
                f"/api/v1/runs/{run_id}/commands",
                json={
                    "command_id": cid,
                    "expected_revision": rev,
                    "action": "observation.ingest",
                    "args": args,
                },
                headers=headers,
            )
            assert resp.status_code == 201
            cmd_done = _wait_cmd(client, cid)
            assert cmd_done["status"] == "acknowledged"
            rev = cmd_done["revision"]
            job_done = _wait_job(client, jobs.id_for(cid))
            assert job_done["status"] == "completed"
            with store.connect() as conn:
                rows = receipts.find_by_source_event(conn, run_id, args["source"], args["event_id"])
            assert [r["outcome"] for r in rows] == [expected_outcome]

        # Re-sending the same (source, event_id) under a fresh command_id deduplicates at API level.
        dup_resp = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-Q-MISS-REPLAY",
                "expected_revision": rev,
                "action": "observation.ingest",
                "args": cases[0][1],
            },
            headers=headers,
        )
        assert dup_resp.status_code == 201
        dup_done = _wait_cmd(client, "CMD-Q-MISS-REPLAY")
        assert dup_done["status"] == "acknowledged"
        rev = dup_done["revision"]
        with store.connect() as conn:
            dup_rows = receipts.find_by_source_event(conn, run_id, "quality_case", "S003-Q101")
            assert [r["outcome"] for r in dup_rows] == ["quarantined", "duplicate"]
            dup_job = jobs.job(conn, jobs.id_for("CMD-Q-MISS-REPLAY"))
            assert dup_job is None
            # Quarantined V01 kept missing_soc without coercing SoC to zero; V02 recovered cleanly.
            v1_row = (
                conn.execute(
                    select(VehicleState).where(
                        VehicleState.run_id == run_id, VehicleState.vehicle_id == "S003-V01"
                    )
                )
                .mappings()
                .one()
            )
            v2_row = (
                conn.execute(
                    select(VehicleState).where(
                        VehicleState.run_id == run_id, VehicleState.vehicle_id == "S003-V02"
                    )
                )
                .mappings()
                .one()
            )
            assert (v1_row["quality_status"], v1_row["activity"]) == ("missing_soc", "quarantined")
            assert v1_row["soc_pct"] > 0.0
            assert v2_row["quality_status"] == "valid"
            assert v2_row["soc_pct"] == pytest.approx(v1_soc + 1.0)


def test_snapshot_resume_via_api_worker_locks_started_tasks_across_faults(store: Engine) -> None:
    """Killing worker mid-shift, injecting faults, and resuming finishes committed work cleanly."""
    app = app_on(_dsn(store), max_workers=2, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)
        asked = client.post(
            "/api/v1/runs",
            json={"scenario_id": "S003", "policy": "rolling_heuristic", "seed": 20261212},
            headers=headers,
        )
        run_id = asked.json()["run_id"]
        assert _wait_job(client, asked.json()["job_id"])["status"] == "completed"

        # Advance past first wave so multiple tasks are in STARTED state.
        adv1 = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 140.0},
            headers=headers,
        )
        assert _wait_job(client, adv1.json()["job_id"])["status"] == "completed"
        snap = client.post(f"/api/v1/runs/{run_id}/snapshot", headers=headers)
        assert _wait_job(client, snap.json()["job_id"])["status"] == "completed"

        with store.connect() as conn:
            started_before = {
                row["task_id"]
                for row in conn.execute(
                    select(TaskState.task_id).where(
                        TaskState.run_id == run_id, TaskState.status == "started"
                    )
                ).mappings()
            }
            assert started_before
            sim_now = client.get(f"/api/v1/runs/{run_id}").json()["sim_time_min"]

        # Kill the leased worker process to force fresh snapshot restore on the next job.
        old_pid = client.get(f"/api/v1/runs/{run_id}").json()["worker"]["pid"]
        assert old_pid is not None
        app.state.worker_pool.release(run_id, kill=True)
        _poll(
            lambda: client.get(f"/api/v1/runs/{run_id}").json(),
            lambda r: r["worker"]["state"] == "none",
        )

        # Queue a disturbance + data quality observation via /commands on the snapshot-backed run.
        inj = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-RES-DIST",
                "expected_revision": 0,
                "action": "disturbance.inject",
                "args": {
                    "event_id": "D-RES-1",
                    "event_type": "travel_time_surge",
                    "start_min": sim_now + 5.0,
                    "duration_min": 40.0,
                    "target_id": "all_edges",
                    "magnitude": 1.2,
                    "unit": "travel_time_multiplier",
                },
            },
            headers=headers,
        )
        assert inj.status_code == 201
        assert _wait_cmd(client, "CMD-RES-DIST")["status"] == "acknowledged"
        assert _wait_job(client, jobs.id_for("CMD-RES-DIST"))["status"] == "completed"

        obs = client.post(
            f"/api/v1/runs/{run_id}/commands",
            json={
                "command_id": "CMD-RES-OBS",
                "expected_revision": 1,
                "action": "observation.ingest",
                "args": {
                    "source": "quality_case",
                    "event_id": "OBS-RES-1",
                    "entity_type": "vehicle",
                    "entity_id": "S003-V03",
                    "field": "initial_soc_pct",
                    "value": None,
                    "fault_type": "missing_soc",
                },
            },
            headers=headers,
        )
        assert obs.status_code == 201
        assert _wait_cmd(client, "CMD-RES-OBS")["status"] == "acknowledged"
        assert _wait_job(client, jobs.id_for("CMD-RES-OBS"))["status"] == "completed"

        adv2 = client.post(
            f"/api/v1/runs/{run_id}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert _wait_job(client, adv2.json()["job_id"])["status"] == "completed"
        finished = client.get(f"/api/v1/runs/{run_id}").json()
        assert (finished["status"], finished["outcome"]) == ("finished", "completed")

        with store.connect() as conn:
            # Every task that was already STARTED before snapshot finished cleanly.
            for task_id in started_before:
                status = conn.execute(
                    select(TaskState.status).where(
                        TaskState.run_id == run_id, TaskState.task_id == task_id
                    )
                ).scalar_one()
                assert status in ("completed", "completed_after_shift")

            dist_types = {
                row[0]
                for row in conn.execute(
                    select(SimEvent.type).where(
                        SimEvent.run_id == run_id,
                        SimEvent.type.in_(
                            ("disturbance.injected", "disturbance.applied", "disturbance.expired")
                        ),
                    )
                ).all()
            }
            assert dist_types == {
                "disturbance.injected",
                "disturbance.applied",
                "disturbance.expired",
            }

            rcpt_count = conn.execute(
                select(func.count())
                .select_from(ObservationReceipt)
                .where(ObservationReceipt.run_id == run_id)
            ).scalar_one()
            assert rcpt_count == 1
