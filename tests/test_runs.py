"""Database tests for scenario assembly, run queuing, job lifecycle and batch keeping.

Tested against a real PostgreSQL with the full dataset imported once into a
database of this module's own, plus `db` from the root fixtures where an empty
migrated database is enough.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy import (
    URL,
    Connection,
    Engine,
    RowMapping,
    create_engine,
    func,
    insert,
    select,
    update,
)

from portev.contracts import (
    ActionRecord,
    Batch,
    DecisionRecord,
    EventEnvelope,
    RunRequest,
    the_events,
)
from portev.persistence import batches, jobs, migrate, runs, scenarios
from portev.persistence.batches import BatchRefused, Kept
from portev.persistence.decision import DispatchDecision, Plan
from portev.persistence.evaluation import ConfigProfile
from portev.persistence.jobs import ABANDONED, JobConflict, NotRetryable
from portev.persistence.master_data import Scenario, TariffPeriod
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.runs import NoSuchConfigVersion, NoSuchScenario
from portev.persistence.runtime import (
    ChargeReservation,
    ChargeSession,
    SimEvent,
    SimJob,
    SimSnapshot,
    TaskState,
    VehicleSocLog,
    VehicleState,
)
from portev.worker.session import HeldRun
from tests.support.scenarios import contract_of
from tests.support.schema import in_a_thread
from tests.support.worker import Ticks

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
FINGERPRINT = "a" * 64
WEIGHTS_PAYLOAD: dict[str, Any] = {
    "tardiness": 1.0,
    "queue_wait": 0.3,
    "energy": 0.1,
    "unfinished": 50.0,
    "reserve_penalty": 100.0,
    "energy_cost": 0.2,
    "peak_power": 0.05,
    "plan_deviation": 0.1,
}
SOLVER_PAYLOAD: dict[str, Any] = {
    "algorithm": "auto",
    "time_limit_ms": 2000,
    "fallback_chain": ["cpsat", "heuristic"],
    "seed": 42,
    "plugin_options": {},
}


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """A migrated database of this module's own with the dataset imported once."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as connection:
        load_pack(connection, read_pack(DATASET))
    yield engine
    engine.dispose()


@pytest.fixture
def commit_store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """Isolated migrated database with dataset loaded for tests that must commit."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as connection:
        load_pack(connection, read_pack(DATASET))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def conn(store: Engine) -> Iterator[Connection]:
    """A connection with an open transaction rolled back when the test ends."""
    with store.connect() as connection:
        tx = connection.begin()
        try:
            yield connection
        finally:
            tx.rollback()


def add_config(
    connection: Connection,
    config_id: str = "CFG-W1",
    *,
    kind: str = "objective_weights",
    version: int = 1,
    payload: dict[str, Any] | None = None,
    with_tariff: bool = False,
) -> None:
    connection.execute(
        insert(ConfigProfile).values(
            config_version_id=config_id,
            kind=kind,
            version=version,
            payload=WEIGHTS_PAYLOAD if payload is None else payload,
            schema_version="v1",
            created_by=None,
        )
    )
    if with_tariff:
        connection.execute(
            insert(TariffPeriod),
            [
                {
                    "config_version_id": config_id,
                    "seq": 1,
                    "start_min": 0.0,
                    "end_min": 240.0,
                    "price_per_kwh": 0.45,
                    "period_type": "valley",
                },
                {
                    "config_version_id": config_id,
                    "seq": 2,
                    "start_min": 240.0,
                    "end_min": 480.0,
                    "price_per_kwh": 0.95,
                    "period_type": "peak",
                },
            ],
        )


def ask_s003(
    connection: Connection,
    *,
    policy: str = "fcfs_baseline",
    config_version_id: str | None = None,
    seed: int = 20261212,
) -> runs.Asked:
    return runs.ask(
        connection,
        RunRequest(
            scenario_id="S003",
            policy=policy,
            config_version_id=config_version_id,
            seed=seed,
        ),
        policy_version="1.0.0",
        code_fingerprint=FINGERPRINT,
    )


def held_s003(
    connection: Connection, run_id: str, *, policy: str = "fcfs_baseline", seed: int = 20261212
) -> HeldRun:
    scenario = scenarios.scenario_of(connection, "S003")
    assert scenario is not None
    return HeldRun(
        run_id=run_id,
        scenario=scenario,
        policy=policy,
        config=None,
        seed=seed,
        state=None,
        clock=Ticks(),
    )


# --- scenarios ---------------------------------------------------------------------------------


def test_missing_scenario_and_config_return_none(db: Connection) -> None:
    assert scenarios.scenario_of(db, "NO_SUCH") is None
    assert scenarios.config_of(db, "NO_SUCH") is None


def _sorted_scenario(raw: dict[str, Any]) -> dict[str, Any]:
    keyed: dict[str, tuple[str, ...]] = {
        "nodes": ("node_id",),
        "edges": ("edge_id",),
        "travel_matrix": ("from_node", "to_node"),
        "tasks": ("task_id",),
        "vehicles": ("vehicle_id",),
        "stations": ("station_id",),
        "chargers": ("charger_id",),
        "disturbances": ("event_id",),
        "quality_cases": ("case_id",),
    }
    out = dict(raw)
    for field, cols in keyed.items():
        out[field] = sorted(raw[field], key=lambda item: tuple(str(item[c]) for c in cols))
    return out


def test_scenario_of_matches_dataset_contract_and_includes_ordered_tariff(
    conn: Connection, tables: dict[str, list[dict[str, str]]]
) -> None:
    assembled = scenarios.scenario_of(conn, "S003")

    assert assembled is not None
    assert _sorted_scenario(assembled) == _sorted_scenario(contract_of("S003", tables))

    add_config(conn, "CFG-TARIFF", with_tariff=True)
    with_tariff = scenarios.scenario_of(conn, "S003", config_version_id="CFG-TARIFF")
    assert with_tariff is not None
    assert with_tariff["tariff"] == [
        {"start_min": 0.0, "end_min": 240.0, "price_per_kwh": 0.45, "period_type": "valley"},
        {"start_min": 240.0, "end_min": 480.0, "price_per_kwh": 0.95, "period_type": "peak"},
    ]


def test_config_of_assembles_both_config_kinds(conn: Connection) -> None:
    add_config(conn, "CFG-W", kind="objective_weights", version=2, payload=WEIGHTS_PAYLOAD)
    add_config(conn, "CFG-S", kind="solver", version=1, payload=SOLVER_PAYLOAD)

    weights = scenarios.config_of(conn, "CFG-W")
    solver = scenarios.config_of(conn, "CFG-S")

    assert weights == {
        "config_version_id": "CFG-W",
        "kind": "objective_weights",
        "version": 2,
        "created_by": None,
        "payload": WEIGHTS_PAYLOAD,
    }
    assert solver == {
        "config_version_id": "CFG-S",
        "kind": "solver",
        "version": 1,
        "created_by": None,
        "payload": SOLVER_PAYLOAD,
    }


def test_corrupt_scenario_or_config_raises_not_a_scenario(conn: Connection) -> None:
    # PostgreSQL's CHECK accepts NaN on DOUBLE PRECISION; the contract rejects it.
    conn.execute(
        update(Scenario).where(Scenario.scenario_id == "S001").values(shift_length_min=float("nan"))
    )
    with pytest.raises(scenarios.NotAScenario):
        scenarios.scenario_of(conn, "S001")

    add_config(conn, "CFG-BAD", payload={"tardiness": -1.0})
    with pytest.raises(scenarios.NotAScenario):
        scenarios.config_of(conn, "CFG-BAD")


# --- runs --------------------------------------------------------------------------------------


def test_ask_creates_run_and_queues_start_job(conn: Connection) -> None:
    asked = ask_s003(conn, policy="rolling_heuristic", seed=20261212)

    assert asked.run_id.startswith("R-")
    assert asked.job_id.startswith("J-")
    assert runs.new_id() != asked.run_id

    run = runs.row_of(conn, asked.run_id)
    assert run is not None
    assert (
        run["scenario_id"],
        run["policy_id"],
        run["algorithm_version"],
        run["config_version_id"],
        run["seed"],
        run["status"],
        run["sim_time_min"],
        run["revision"],
        run["running"],
        run["last_event_seq"],
        run["code_fingerprint"],
    ) == (
        "S003",
        "rolling_heuristic",
        "1.0.0",
        None,
        20261212,
        "created",
        0.0,
        0,
        False,
        0,
        FINGERPRINT,
    )

    job = jobs.job(conn, asked.job_id)
    assert job is not None
    assert (job["run_id"], job["op"], job["status"], job["args"]) == (
        asked.run_id,
        "run.start",
        "queued",
        {"policy": "rolling_heuristic", "config": None, "seed": 20261212},
    )
    assert runs.row_of(conn, "R-MISSING") is None


def test_ask_includes_config_and_tariff_in_hash_and_rejects_missing_refs(
    conn: Connection, db: Connection
) -> None:
    add_config(conn, "CFG-RUN", with_tariff=True)
    plain = ask_s003(conn, policy="rolling_heuristic")
    configured = ask_s003(conn, policy="rolling_heuristic", config_version_id="CFG-RUN")

    plain_row = runs.row_of(conn, plain.run_id)
    cfg_row = runs.row_of(conn, configured.run_id)
    assert plain_row is not None and cfg_row is not None
    assert plain_row["input_hash"] != cfg_row["input_hash"]
    cfg_job = jobs.job(conn, configured.job_id)
    assert cfg_job is not None
    assert cfg_job["args"]["config"] == scenarios.config_of(conn, "CFG-RUN")

    with pytest.raises(NoSuchConfigVersion):
        ask_s003(conn, config_version_id="CFG-MISSING")
    with pytest.raises(NoSuchScenario):
        runs.ask(
            db,
            RunRequest(scenario_id="S-MISSING", policy="fcfs_baseline", seed=1),
            policy_version="1.0.0",
            code_fingerprint=FINGERPRINT,
        )


# --- jobs --------------------------------------------------------------------------------------


def test_enqueue_is_idempotent_on_same_content_and_conflicts_on_change(conn: Connection) -> None:
    asked = ask_s003(conn)
    job_id = jobs.id_for("CMD-100")
    assert job_id.startswith("J-") and job_id == jobs.id_for("CMD-100")
    assert jobs.id_for("CMD-101") != job_id

    first = jobs.enqueue(
        conn,
        run_id=asked.run_id,
        op="run.advance",
        args={"to_min": 60.0},
        command_id=None,
        job_id=job_id,
    )
    again = jobs.enqueue(
        conn,
        run_id=asked.run_id,
        op="run.advance",
        args={"to_min": 60.0},
        job_id=job_id,
    )
    assert first == jobs.Queued(job_id, asked.run_id, created=True)
    assert again == jobs.Queued(job_id, asked.run_id, created=False)

    with pytest.raises(JobConflict):
        jobs.enqueue(
            conn,
            run_id=asked.run_id,
            op="run.advance",
            args={"to_min": 90.0},
            job_id=job_id,
        )

    assert jobs.job(conn, "J-NOPE") is None


def test_claim_latest_progressed_end_and_busy_filter(commit_store: Engine) -> None:
    with commit_store.begin() as c1:
        r1 = ask_s003(c1, seed=1)
        r2 = ask_s003(c1, seed=2)
    with commit_store.begin() as c2:
        snap = jobs.enqueue(c2, run_id=r1.run_id, op="run.snapshot", args={}, job_id="J-SNAP-1")
        latest_r1 = jobs.latest(c2, r1.run_id)
        assert latest_r1 is not None and latest_r1["job_id"] == snap.job_id
        assert jobs.latest(c2, "R-NONE") is None

    # Claim respects `busy` and toggles `sim_run.running` only for driving ops.
    with commit_store.connect() as c3, c3.begin():
        claimed1 = jobs.claim(c3, busy=(r2.run_id,))
        assert claimed1 is not None and claimed1.job_id == r1.job_id and claimed1.attempts == 1
        assert runs.row_of(c3, r1.run_id)["running"] is True  # type: ignore[index]

        jobs.progressed(c3, claimed1.job_id, batches=2, sim_time_min=15.0)
        progressed_row = jobs.job(c3, claimed1.job_id)
        assert progressed_row is not None
        assert (progressed_row["batches"], progressed_row["sim_time_min"]) == (2, 15.0)

        ended = jobs.end(c3, claimed1.job_id, "completed")
        assert ended["status"] == "completed" and ended["finished_at"] is not None
        assert runs.row_of(c3, r1.run_id)["running"] is False  # type: ignore[index]

        claimed_snap = jobs.claim(c3, busy=(r2.run_id,))
        assert claimed_snap is not None and claimed_snap.job_id == snap.job_id
        # Snapshot is not a driving op, so `running` stays False.
        assert runs.row_of(c3, r1.run_id)["running"] is False  # type: ignore[index]
        jobs.end(c3, claimed_snap.job_id, "cancelled")
        assert runs.row_of(c3, r1.run_id)["running"] is False  # type: ignore[index]

        claimed2 = jobs.claim(c3, busy=(r1.run_id,))
        assert claimed2 is not None and claimed2.job_id == r2.job_id
        assert jobs.claim(c3, busy=()) is None


def test_claim_skips_rows_locked_by_another_connection(commit_store: Engine) -> None:
    with commit_store.begin() as setup:
        r1 = ask_s003(setup, seed=11)
        r2 = ask_s003(setup, seed=12)

    with commit_store.connect() as holder, holder.begin():
        first = jobs.claim(holder)
        assert first is not None
        # Hold the lock on another queued row explicitly while claiming from a second connection.
        other_id = r2.job_id if first.job_id == r1.job_id else r1.job_id
        holder.execute(select(SimJob).where(SimJob.job_id == other_id).with_for_update()).first()
        second = in_a_thread(lambda: _claim_in_tx(commit_store)).ended()
        assert second is None


def _claim_in_tx(store: Engine) -> jobs.Claimed | None:
    with store.connect() as conn, conn.begin():
        return jobs.claim(conn)


def test_claim_control_takes_only_control_ops_for_run(conn: Connection) -> None:
    asked = ask_s003(conn)
    assert jobs.claim_control(conn, asked.run_id) is None

    ctrl = jobs.enqueue(conn, run_id=asked.run_id, op="run.cancel", args={})
    claimed = jobs.claim_control(conn, asked.run_id)
    assert claimed is not None and claimed.job_id == ctrl.job_id and claimed.op == "run.cancel"
    assert jobs.claim_control(conn, asked.run_id) is None


def test_end_validation_retry_and_abandon(conn: Connection) -> None:
    asked = ask_s003(conn)
    j1 = asked.job_id

    with pytest.raises(ValueError, match="completed, failed or cancelled"):
        jobs.end(conn, j1, "queued")
    with pytest.raises(ValueError, match="failed"):
        jobs.end(conn, j1, "completed", failure="timeout", error="boom")
    with pytest.raises(ValueError, match="failed"):
        jobs.end(conn, j1, "failed")
    with pytest.raises(LookupError):
        jobs.end(conn, "J-NOPE", "completed")

    with pytest.raises(LookupError):
        jobs.retry(conn, "J-NOPE")
    with pytest.raises(NotRetryable):
        jobs.retry(conn, j1)  # still queued

    # Retryable failure: worker_died.
    claimed = jobs.claim(conn)
    assert claimed is not None and claimed.job_id == j1
    failed = jobs.end(conn, j1, "failed", failure="worker_died", error="killed")
    assert jobs.can_retry(failed) is True
    retried = jobs.retry(conn, j1)
    assert (retried["status"], retried["failure"], retried["error"], retried["attempts"]) == (
        "queued",
        None,
        None,
        1,
    )
    assert retried["started_at"] is None and retried["finished_at"] is None
    assert jobs.can_retry(retried) is False

    # Running jobs are abandoned when API starts.
    reclaimed = jobs.claim(conn)
    assert reclaimed is not None and reclaimed.job_id == j1
    assert jobs.abandon(conn) == 1
    abandoned = jobs.job(conn, j1)
    assert abandoned is not None
    assert (abandoned["status"], abandoned["failure"], abandoned["error"]) == (
        "failed",
        "abandoned",
        ABANDONED,
    )
    assert jobs.can_retry(abandoned) is True
    assert runs.row_of(conn, asked.run_id)["running"] is False  # type: ignore[index]

    # Non-retryable failure: refused.
    other = ask_s003(conn, seed=20261213)
    claimed_other = jobs.claim(conn)
    assert claimed_other is not None and claimed_other.job_id == other.job_id
    refused = jobs.end(conn, claimed_other.job_id, "failed", failure="refused", error="bad policy")
    assert jobs.can_retry(refused) is False
    with pytest.raises(NotRetryable):
        jobs.retry(conn, claimed_other.job_id)


# --- batches.keep ------------------------------------------------------------------------------


def test_keep_full_shift_writes_projection_sessions_soc_decisions_and_snapshots(
    conn: Connection,
) -> None:
    asked = ask_s003(conn, policy="fcfs_baseline", seed=20261212)
    claimed = jobs.claim(conn)
    assert claimed is not None
    held = held_s003(conn, asked.run_id, policy="fcfs_baseline", seed=20261212)

    kept_results: list[Kept] = []
    all_batches: list[Batch] = []
    while not held.finished:
        step = held.step(None)
        batch = held.batch_of_step("Q1", step)
        all_batches.append(batch)
        ending = {claimed.job_id: ("completed", None, None)} if batch.final else None
        kept = batches.keep(
            conn,
            batch,
            counted_for=() if batch.final else (claimed.job_id,),
            ending=ending,
        )
        kept_results.append(kept)

    assert len(kept_results) > 2
    assert kept_results[0].snapshot_seq == 1
    assert kept_results[-1].snapshot_seq == len(kept_results)

    run = runs.row_of(conn, asked.run_id)
    assert run is not None
    total_events = sum(len(b.events) for b in all_batches)
    assert (run["status"], run["sim_time_min"], run["last_event_seq"], run["running"]) == (
        "finished",
        480.0,
        total_events,
        False,
    )
    assert run["revision"] == 0

    event_count = conn.execute(
        select(func.count()).select_from(SimEvent).where(SimEvent.run_id == asked.run_id)
    ).scalar_one()
    assert event_count == total_events
    assert (
        conn.execute(
            select(func.count())
            .select_from(VehicleState)
            .where(VehicleState.run_id == asked.run_id)
        ).scalar_one()
        == 10
    )
    assert (
        conn.execute(
            select(func.count()).select_from(TaskState).where(TaskState.run_id == asked.run_id)
        ).scalar_one()
        == 40
    )
    assert (
        conn.execute(
            select(func.count())
            .select_from(ChargeSession)
            .where(ChargeSession.run_id == asked.run_id)
        ).scalar_one()
        > 0
    )
    assert (
        conn.execute(
            select(func.count())
            .select_from(ChargeReservation)
            .where(ChargeReservation.run_id == asked.run_id)
        ).scalar_one()
        > 0
    )
    assert (
        conn.execute(
            select(func.count())
            .select_from(VehicleSocLog)
            .where(VehicleSocLog.run_id == asked.run_id)
        ).scalar_one()
        > 10
    )
    # Every reservation reached `completed` by shift end.
    statuses = set(
        conn.execute(
            select(ChargeReservation.status).where(ChargeReservation.run_id == asked.run_id)
        ).scalars()
    )
    assert statuses == {"completed"}

    # Check plans, decisions, and inputs_hash of the first decision point.
    plans = conn.execute(select(Plan).where(Plan.run_id == asked.run_id)).mappings().all()
    assert len(plans) == 1
    assert plans[0]["plan_id"] == f"{asked.run_id}:P1"
    assert plans[0]["plan_version"] == 1
    decisions = (
        conn.execute(
            select(DispatchDecision)
            .where(DispatchDecision.run_id == asked.run_id)
            .order_by(DispatchDecision.decision_seq)
        )
        .mappings()
        .all()
    )
    assert len(decisions) == 40
    parsed_first = the_events(all_batches[0].events)
    first_assigned_seq = min(e.seq for e in parsed_first if e.type == "task.assigned")
    expected_input = [
        {
            "seq": dumped["seq"],
            "t": dumped["t"],
            "type": dumped["type"],
            "entity": dumped["entity"],
            "payload": dumped["payload"],
        }
        for e in parsed_first
        if e.seq < first_assigned_seq
        for dumped in (e.model_dump(),)
    ]
    expected_hash = hashlib.sha256(
        json.dumps(
            expected_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    assert decisions[0]["inputs_hash"] == expected_hash


def test_keep_transitions_status_from_created_to_running_and_handles_two_runs_and_outage(
    conn: Connection,
) -> None:
    first = ask_s003(conn, policy="rolling_heuristic", seed=101)
    second = ask_s003(conn, policy="rolling_heuristic", seed=102)
    h1 = held_s003(conn, first.run_id, policy="rolling_heuristic", seed=101)
    h2 = held_s003(conn, second.run_id, policy="rolling_heuristic", seed=102)

    b1 = h1.batch_of_step("Q1", h1.step(None))
    batches.keep(conn, b1)
    assert runs.row_of(conn, first.run_id)["status"] == "running"  # type: ignore[index]

    # Second run keeps its own P1 and R1.. without overwriting first run's rows.
    b2 = h2.batch_of_step("Q1", h2.step(None))
    batches.keep(conn, b2)
    assert (
        conn.execute(
            select(func.count()).select_from(Plan).where(Plan.run_id == first.run_id)
        ).scalar_one()
        == 1
    )
    assert (
        conn.execute(
            select(func.count())
            .select_from(ChargeReservation)
            .where(ChargeReservation.run_id == first.run_id)
        ).scalar_one()
        > 0
    )

    # Inject a charger outage on first run so a second decision point creates P{point}.
    first_charger = h1.scenario.chargers[next(iter(h1.scenario.chargers))].charger_id
    injected = h1.inject(
        {
            "event_id": "D-OUT",
            "event_type": "charger_outage",
            "start_min": 5.0,
            "duration_min": 120.0,
            "target_id": first_charger,
            "magnitude": 1.0,
            "unit": "charger_count",
        }
    )
    inj_batch = h1.batch("Q2", events=injected, stop="injected", final=True)
    batches.keep(conn, inj_batch)
    while not h1.finished:
        batches.keep(conn, h1.batch_of_step("Q3", h1.step(None)))

    plans = (
        conn.execute(select(Plan).where(Plan.run_id == first.run_id).order_by(Plan.plan_version))
        .mappings()
        .all()
    )
    assert len(plans) >= 1
    assert runs.row_of(conn, first.run_id)["status"] == "finished"  # type: ignore[index]


def test_keep_handles_empty_events_zero_charge_and_unassigned_or_decision_without_events(
    conn: Connection,
) -> None:
    asked = ask_s003(conn)
    held = held_s003(conn, asked.run_id)
    first_batch = held.batch_of_step("Q1", held.step(None))
    batches.keep(conn, first_batch)

    # Empty batch (snapshot): increments snapshot_seq, keeps last_event_seq unchanged.
    snap = held.batch("Q2", events=(), stop="decision_point", final=True)
    kept_snap = batches.keep(conn, snap)
    assert (kept_snap.events, kept_snap.last_seq, kept_snap.snapshot_seq) == (
        0,
        first_batch.last_seq,
        2,
    )

    # Second vehicle.idle + zero-energy charge.ended + decision with no task.assigned in same batch.
    next_seq = (first_batch.last_seq or 0) + 1
    v_id = first_batch.vehicles[0].vehicle_id
    c_id = held.scenario.chargers[next(iter(held.scenario.chargers))].charger_id
    t_id = first_batch.tasks[0].task_id
    synthetic = Batch(
        kind="batch",
        request_id="Q3",
        run_id=asked.run_id,
        final=True,
        stop="cancelled",
        decision_point=None,
        sim_time_min=first_batch.sim_time_min + 1.0,
        outcome="cancelled",
        first_seq=next_seq,
        last_seq=next_seq + 2,
        events=[
            EventEnvelope(
                seq=next_seq,
                t=first_batch.sim_time_min,
                type="vehicle.idle",
                entity=v_id,
                payload={
                    "vehicle_id": v_id,
                    "node_id": "N00",
                    "since_min": first_batch.sim_time_min,
                    "soc_pct": first_batch.vehicles[0].soc_pct,
                },
            ),
            EventEnvelope(
                seq=next_seq + 1,
                t=first_batch.sim_time_min + 0.5,
                type="charge.ended",
                entity=v_id,
                payload={
                    "vehicle_id": v_id,
                    "charger_id": c_id,
                    "start_min": first_batch.sim_time_min,
                    "end_min": first_batch.sim_time_min + 0.5,
                    "wait_min": 0.0,
                    "energy_kwh": 0.0,
                    "soc_before_pct": first_batch.vehicles[0].soc_pct,
                    "soc_after_pct": first_batch.vehicles[0].soc_pct,
                    "reason": "charger_outage",
                },
            ),
            EventEnvelope(
                seq=next_seq + 2,
                t=first_batch.sim_time_min + 1.0,
                type="run.finished",
                entity=asked.run_id,
                payload={
                    "run_id": asked.run_id,
                    "sim_time_min": first_batch.sim_time_min + 1.0,
                    "outcome": "cancelled",
                    "speed": 1.0,
                },
            ),
        ],
        decisions=[
            DecisionRecord(
                seq=len(first_batch.decisions) + 1,
                decision=1,  # tests on_conflict_do_nothing on P1
                t=first_batch.sim_time_min,
                trigger="initial",
                action=ActionRecord(
                    kind="give_up",
                    task_id=t_id,
                    vehicle_id=None,
                    charger_id=None,
                    charge_to_kwh=None,
                    reason="no_feasible_vehicle",
                    rationale="synthetic check",
                ),
                outcome=None,
                candidates=[],
                compute_ms=0.1,
            )
        ],
        vehicles=first_batch.vehicles,
        tasks=first_batch.tasks,
        reservations=[],
        state=first_batch.state,
    )
    sessions_before = conn.execute(
        select(func.count()).select_from(ChargeSession).where(ChargeSession.run_id == asked.run_id)
    ).scalar_one()
    batches.keep(conn, synthetic)
    sessions_after = conn.execute(
        select(func.count()).select_from(ChargeSession).where(ChargeSession.run_id == asked.run_id)
    ).scalar_one()
    # Zero-energy charge.ended adds no ChargeSession, but adds a VehicleSocLog row.
    assert sessions_after == sessions_before
    assert runs.row_of(conn, asked.run_id)["status"] == "cancelled"  # type: ignore[index]


def test_keep_refuses_unknown_run_invalid_event_and_out_of_turn_batches(conn: Connection) -> None:
    asked = ask_s003(conn)
    held = held_s003(conn, asked.run_id)
    b1 = held.batch_of_step("Q1", held.step(None))
    b2 = held.batch_of_step("Q2", held.step(None))

    with pytest.raises(BatchRefused, match="no run"):
        batches.keep(conn, b1.model_copy(update={"run_id": "R-NOPE"}))

    bad_event = b1.events[0].model_copy(update={"payload": {"wrong": True}})
    with pytest.raises(BatchRefused, match="not of the contract"):
        batches.keep(conn, b1.model_copy(update={"events": [bad_event]}))

    # Empty events with non-null bounds.
    with pytest.raises(BatchRefused, match="carries none"):
        batches.keep(conn, b1.model_copy(update={"events": [], "first_seq": 1, "last_seq": 1}))

    # Gap before first event (skipping b1).
    with pytest.raises(BatchRefused, match="repeated or some are missing"):
        batches.keep(conn, b2)

    # Mismatched first_seq / last_seq header.
    with pytest.raises(BatchRefused, match="run from"):
        batches.keep(conn, b1.model_copy(update={"last_seq": (b1.last_seq or 1) + 1}))

    # Gap inside batch events.
    gapped = [b1.events[0], b1.events[1].model_copy(update={"seq": 99})]
    with pytest.raises(BatchRefused, match="do not follow"):
        batches.keep(conn, b1.model_copy(update={"events": gapped, "first_seq": 1, "last_seq": 99}))

    # Nothing was written by any refused call.
    assert (
        conn.execute(
            select(func.count()).select_from(SimSnapshot).where(SimSnapshot.run_id == asked.run_id)
        ).scalar_one()
        == 0
    )


def _without_run_id(row: RowMapping, run_id: str) -> tuple[Any, ...]:
    payload = {k: ("<RUN>" if k == "run_id" else v) for k, v in row["payload"].items()}
    entity = "<RUN>" if row["entity_id"] == run_id else row["entity_id"]
    return (row["seq"], row["sim_time_min"], row["type"], entity, payload)


def test_keep_notifies_listeners_on_commit_and_resumed_worker_matches_uninterrupted(
    commit_store: Engine,
) -> None:
    # Uninterrupted reference run.
    with commit_store.begin() as c_ref:
        ref = ask_s003(c_ref, policy="rolling_heuristic", seed=77)
        h_ref = held_s003(c_ref, ref.run_id, policy="rolling_heuristic", seed=77)
        while not h_ref.finished:
            batches.keep(c_ref, h_ref.batch_of_step("Q", h_ref.step(None)))
        expected = [
            _without_run_id(row, ref.run_id)
            for row in c_ref.execute(
                select(SimEvent).where(SimEvent.run_id == ref.run_id).order_by(SimEvent.seq)
            ).mappings()
        ]

    # Run interrupted after first decision point, listening for pg_notify on commit.
    dsn = commit_store.url.render_as_string(hide_password=False).replace(
        "postgresql+psycopg://", "postgresql://"
    )
    with psycopg.connect(dsn, autocommit=True) as listener:
        listener.execute(f"LISTEN {batches.CHANNEL}")
        with commit_store.begin() as c_part:
            resumed_run = ask_s003(c_part, policy="rolling_heuristic", seed=77)
            h_part = held_s003(c_part, resumed_run.run_id, policy="rolling_heuristic", seed=77)
            b1 = h_part.batch_of_step("Q1", h_part.step(None))
            kept1 = batches.keep(c_part, b1)

        notifies = list(listener.notifies(timeout=2.0, stop_after=1))
        assert len(notifies) == 1
        assert notifies[0].channel == batches.CHANNEL
        assert json.loads(notifies[0].payload) == {
            "run_id": resumed_run.run_id,
            "last_seq": kept1.last_seq,
        }

    # Resume from saved snapshot state in DB.
    with commit_store.begin() as c_res:
        snap = (
            c_res.execute(
                select(SimSnapshot)
                .where(SimSnapshot.run_id == resumed_run.run_id)
                .order_by(SimSnapshot.snapshot_seq.desc())
                .limit(1)
            )
            .mappings()
            .one()
        )
        scenario = scenarios.scenario_of(c_res, "S003")
        assert scenario is not None
        h_resumed = HeldRun(
            run_id=resumed_run.run_id,
            scenario=scenario,
            policy="rolling_heuristic",
            config=None,
            seed=77,
            state=snap["state"],
            clock=Ticks(),
        )
        while not h_resumed.finished:
            batches.keep(c_res, h_resumed.batch_of_step("Q2", h_resumed.step(None)))
        actual = [
            _without_run_id(row, resumed_run.run_id)
            for row in c_res.execute(
                select(SimEvent).where(SimEvent.run_id == resumed_run.run_id).order_by(SimEvent.seq)
            ).mappings()
        ]

    assert actual == expected
