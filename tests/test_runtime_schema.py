"""Tests of the tables of groups B, C and D: runs, decisions, configuration, evaluation.

Exhaustive by construction, like tests/test_schema.py, and over the triggers as
well as the constraints: every constraint of these tables has a row here that
breaks it, and every trigger has a statement it refuses.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import (
    Connection,
    Engine,
    Executable,
    delete,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.engine.interfaces import ReflectedIndex
from sqlalchemy.exc import IntegrityError

import portev.persistence.models  # noqa: F401  (every table, not only the master data)
from portev.contracts import EVENT_INFO, EVENT_TYPES
from portev.persistence.base import Base
from tests.support.schema import Case, broken, in_a_thread, rows_in, wait_until_a_writer_waits

TABLES: dict[str, Any] = {table.name: table for table in Base.metadata.sorted_tables}
RESERVATIONS = TABLES["charge_reservation"]
SIM_EVENT = TABLES["sim_event"]

S = "S1"
R = "R1"
HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
ANOTHER_HASH = "0" * 63 + "1"


# --- one valid row for every table -------------------------------------------------------


# The scenario of the run and the configuration version it was computed with.
SCENARIO = {
    "scenario_id": S,
    "seed": 20261210,
    "load_regime": "normal",
    "shift_length_min": 480.0,
    "release_profile": "five_task_waves_for_normal; relative_times_are_synthetic",
    "generation_version": "1.0.0",
    "source_kind": "dataset",
    "pack_hash": None,
}
CONFIG = {
    "config_version_id": "CFG1",
    "kind": "objective_weights",
    "version": 1,
    "payload": {"tardiness": 0.6, "energy": 0.4},
    "schema_version": "v1",
    "created_by": None,
}
RUN = {
    "run_id": R,
    "scenario_id": S,
    "parent_run_id": None,
    "policy_id": "rolling_heuristic",
    "algorithm_version": "0.1.0",
    "config_version_id": "CFG1",
    "seed": 20261210,
    "status": "running",
    "sim_time_min": 121.6,
    "revision": 3,
    "speed": 8.0,
    "running": True,
    "input_hash": HASH,
    "code_fingerprint": ANOTHER_HASH,
}
VEHICLE_STATE = {
    "run_id": R,
    "vehicle_id": "V1",
    "node_id": "N1",
    "activity": "driving",
    "current_task_id": "T1",
    "target_node": "N2",
    "path": ["N1", "N2"],
    "move_t0": 118.0,
    "move_t1": 123.5,
    "soc_pct": 62.5,
    "free_from_min": 123.5,
    "quality_status": "valid",
    "updated_seq": 1,
}
SOC_LOG = {
    "run_id": R,
    "vehicle_id": "V1",
    "seq": 3,
    "sim_time_min": 121.6,
    "soc_pct": 62.5,
    "energy_delta_kwh": -0.42,
}
TASK_STATE = {
    "run_id": R,
    "task_id": "T1",
    "vehicle_id": "V1",
    "status": "completed",
    "plan_version": 2,
    "planned_start_min": 120.0,
    "planned_finish_min": 150.0,
    "actual_start_min": 121.6,
    "actual_finish_min": 139.5378,
    "tardiness_min": 0.0,
    "on_time": True,
}
RESERVATION = {
    "reservation_id": "RES1",
    "run_id": R,
    "vehicle_id": "V1",
    "charger_id": "C1",
    "period": "[200, 260)",
    "status": "active",
    "energy_kwh": 41.2,
    "plan_version": 2,
}
SESSION = {
    "run_id": R,
    "session_id": "CS1",
    "vehicle_id": "V1",
    "charger_id": "C1",
    "arrive_min": 199.0,
    "start_min": 200.0,
    "end_min": 251.3,
    "wait_min": 1.0,
    "energy_kwh": 41.2,
    "soc_before_pct": 28.5,
    "soc_after_pct": 60.2,
}
EVENT = {
    "run_id": R,
    "seq": 1,
    "sim_time_min": 121.6,
    "type": "vehicle.departed",
    "entity_type": "vehicle",
    "entity_id": "V1",
    "payload": {"soc_pct": 62.5},
    "plan_version": 2,
    "command_id": None,
    "source": "worker",
}
SNAPSHOT = {
    "run_id": R,
    "snapshot_seq": 1,
    "sim_time_min": 121.6,
    "last_event_seq": 1,
    "state": {"sim_time_min": 121.6, "vehicles": {"V1": {"soc_pct": 62.5}}},
}
PLAN = {
    "plan_id": "P1",
    "run_id": R,
    "plan_version": 2,
    "base_revision": 2,
    "policy_id": "rolling_heuristic",
    "status": "approved",
    "objective_value": -0.37,
    "kpi_predicted": {"on_time_completion_rate_pct": 90.0},
}
DECISION = {
    "run_id": R,
    "decision_seq": 1,
    "plan_id": "P1",
    "sim_time_min": 121.6,
    "trigger": "task_released",
    "action_type": "assign",
    "task_id": "T1",
    "vehicle_id": "V1",
    "charger_id": None,
    "rationale": "the nearest vehicle with enough charge for the task and the reserve",
    "candidates": [
        {"vehicle_id": "V1", "objective_value": -0.37},
        {"vehicle_id": "V2", "objective_value": -0.52},
    ],
    "objective_value": -0.37,
    "compute_ms": 412.5,
    "inputs_hash": HASH,
}
COMMAND = {
    "command_id": "CMD1",
    "run_id": R,
    "actor": "operator",
    "expected_revision": 3,
    "payload": {"type": "pause"},
    "status": "acknowledged",
    "result": {"revision": 4},
}
# A command still waiting to be delivered: it has no row in the outbox yet.
COMMAND_WAITING = {**COMMAND, "command_id": "CMD2", "status": "queued", "result": None}
OUTBOX = {
    "outbox_id": 1,
    "command_id": "CMD1",
    "status": "delivered",
    "attempts": 1,
    "available_at": datetime(2026, 12, 13, 1, 0, tzinfo=UTC),
    "last_error": None,
}
RECEIPT = {
    "receipt_id": 1,
    "run_id": R,
    "source": "twin",
    "event_id": "OBS1",
    "entity_id": "V1",
    "field": "soc_pct",
    "outcome": "applied",
    "before_value": 62.5,
    "after_value": 61.9,
}
ACTION = {
    "action_id": "UA1",
    "run_id": R,
    "actor": "operator",
    "action": "approve",
    "target": "P1",
    "reason": None,
    "diff": None,
}
# The KPI of the shift, with the numbers of the KPI of the baseline.
KPI = {
    "run_id": R,
    "scope": "shift",
    "task_count": 40,
    "completed_tasks": 40,
    "completion_rate_pct": 100.0,
    "on_time_tasks": 36,
    "on_time_completion_rate_pct": 90.0,
    "mean_tardiness_min": 2.194,
    "p90_tardiness_min": 6.0,
    "charging_sessions": 11,
    "mean_charge_wait_min_per_session": 3.2,
    "total_charge_queue_min": 35.2,
    "total_energy_used_kwh": 495.44,
    "energy_per_completed_task_kwh": 12.386,
    "total_charge_delivered_kwh": 300.5,
    "reserve_violations": 0,
    "unassigned_tasks": 0,
    "energy_cost": 210.5,
    "peak_charge_power_kw": 180.0,
    "vehicle_utilization_pct": 72.4,
    "quality_handling_rate_pct": 100.0,
    "replan_latency_p50_ms": 180.0,
    "replan_latency_p95_ms": 1200.0,
    "replan_latency_max_ms": 1700.0,
}
TASK_RESULT = {
    "run_id": R,
    "task_id": "T1",
    "status": "completed",
    "vehicle_id": "V1",
    "release_min": 0.374,
    "deadline_min": 36.201,
    "task_start_min": 2.723,
    "task_finish_min": 29.84,
    "tardiness_min": 0.0,
    "on_time": True,
    "charger_id": None,
    "charge_wait_min": 0.0,
    "charge_kwh": 0.0,
    "soc_before_pct": 66.438,
    "soc_after_pct": 56.974,
    "energy_kwh": 11.812,
    "empty_distance_km": 0.5987,
}
JOB = {
    "job_id": "J1",
    "suite": "scenario-set-v1",
    "seeds": [20261210, 1],
    "status": "queued",
    "lease_until": None,
}
TRIAL = {
    "job_id": "J1",
    "scenario_id": S,
    "policy_id": "rolling_heuristic",
    "seed": 20261210,
    "metrics": {"on_time_completion_rate_pct": 90.17},
    "artifacts_path": None,
}
MODEL = {
    "model_id": "RL1",
    "algorithm": "ppo",
    "train_run_ref": None,
    "weights_path": "artifacts/ppo-1.pt",
    "weights_hash": HASH,
    "obs_schema_version": "v1",
    "metrics": {"mean_reward": 12.5},
}
# A job of the simulation worker, asked for by a command and at it.
SIM_JOB = {
    "job_id": "SJ1",
    "run_id": R,
    "op": "run.inject",
    "args": {"disturbance": {"event_id": "D1"}},
    "status": "running",
    "command_id": None,
    "attempts": 1,
    "batches": 0,
    "sim_time_min": 121.6,
    "failure": None,
    "error": None,
}

# One run, with one row in every table, in the order the rows refer to each
# other: what the run holds, what was planned and decided, what was commanded
# and observed, and what it scored.
VALID = {
    "config_profile": [CONFIG],
    "scenario": [SCENARIO],
    "sim_run": [RUN],
    "vehicle_state": [VEHICLE_STATE],
    "vehicle_soc_log": [SOC_LOG],
    "task_state": [TASK_STATE],
    "charge_reservation": [RESERVATION],
    "charge_session": [SESSION],
    "sim_event": [EVENT],
    "sim_snapshot": [SNAPSHOT],
    "plan": [PLAN],
    "dispatch_decision": [DECISION],
    "command": [COMMAND, COMMAND_WAITING],
    "command_outbox": [OUTBOX],
    "sim_job": [SIM_JOB],
    "observation_receipt": [RECEIPT],
    "user_action": [ACTION],
    "kpi_result": [KPI],
    "kpi_task_result": [TASK_RESULT],
    "evaluation_job": [JOB],
    "evaluation_trial": [TRIAL],
    "rl_model": [MODEL],
}

# A second row for every table, valid as it is and of the same run, so that a
# row derived from it can be written on its own. The rows that break a
# constraint are derived from these: a broken row differs from a valid one only
# in the field that breaks the constraint.
OTHER = {
    "config_profile": {
        **CONFIG,
        "config_version_id": "CFG2",
        "kind": "solver",
        "payload": {"time_limit_s": 30},
    },
    "scenario": {**SCENARIO, "scenario_id": "S2"},
    # Of the same scenario and the same configuration version as R1, so that a
    # row derived from it breaks the one constraint it is written for.
    "sim_run": {
        **RUN,
        "run_id": "R2",
        "seed": 1,
        "status": "created",
        "sim_time_min": 0.0,
        "revision": 0,
        "speed": 1.0,
        "running": False,
    },
    "vehicle_state": {
        **VEHICLE_STATE,
        "vehicle_id": "V2",
        "activity": "idle",
        "current_task_id": None,
        "target_node": None,
        "path": None,
        "move_t0": None,
        "move_t1": None,
        "soc_pct": 55.0,
        "free_from_min": 0.0,
    },
    "vehicle_soc_log": {
        **SOC_LOG,
        "vehicle_id": "V2",
        "seq": 1,
        "sim_time_min": 0.0,
        "soc_pct": 55.0,
        "energy_delta_kwh": 0.0,
    },
    "task_state": {
        **TASK_STATE,
        "task_id": "T2",
        "vehicle_id": None,
        "status": "pending",
        "plan_version": None,
        "planned_start_min": None,
        "planned_finish_min": None,
        "actual_start_min": None,
        "actual_finish_min": None,
        "tardiness_min": None,
        "on_time": None,
    },
    "charge_reservation": {
        **RESERVATION,
        "reservation_id": "RES2",
        "vehicle_id": "V2",
        "charger_id": "C2",
        "period": "[100, 150)",
        "status": "completed",
        "energy_kwh": 20.0,
        "plan_version": 1,
    },
    "charge_session": {
        **SESSION,
        "session_id": "CS2",
        "vehicle_id": "V2",
        "charger_id": "C2",
        "arrive_min": 99.0,
        "start_min": 100.0,
        "end_min": 130.0,
        "energy_kwh": 20.0,
        "soc_before_pct": 30.0,
        "soc_after_pct": 45.4,
    },
    "sim_event": {
        **EVENT,
        "seq": 2,
        "sim_time_min": 123.5,
        "type": "vehicle.arrived",
        "payload": {"node_id": "N2"},
    },
    "sim_snapshot": {**SNAPSHOT, "snapshot_seq": 2, "sim_time_min": 123.5},
    "plan": {
        **PLAN,
        "plan_id": "P2",
        "plan_version": 3,
        "base_revision": 3,
        "status": "proposed",
    },
    # Of the plan that is in the valid rows, so that a row derived from it
    # breaks the one constraint it is written for.
    "dispatch_decision": {
        **DECISION,
        "decision_seq": 2,
        "plan_id": "P1",
        "sim_time_min": 123.5,
        "trigger": "vehicle_idle",
        "action_type": "charge",
        "task_id": None,
        "vehicle_id": "V2",
        "charger_id": "C2",
        "rationale": "the vehicle is low and the charger is free",
        "candidates": [{"vehicle_id": "V2", "charger_id": "C2", "objective_value": -0.1}],
        "objective_value": -0.1,
    },
    "command": {**COMMAND_WAITING, "command_id": "CMD3", "expected_revision": 4},
    "command_outbox": {
        **OUTBOX,
        "outbox_id": 2,
        "command_id": "CMD2",
        "status": "queued",
        "attempts": 0,
        "last_error": None,
    },
    # The second job is over, and failed: one that goes on has no moment it ended.
    "sim_job": {
        **SIM_JOB,
        "job_id": "SJ2",
        "op": "run.cancel",
        # Asked for by the command that was acknowledged.
        "command_id": "CMD1",
        "status": "failed",
        "failure": "worker_died",
        "error": "The worker process ended while the job ran.",
        "started_at": datetime(2026, 12, 13, 1, 0, tzinfo=UTC),
        "finished_at": datetime(2026, 12, 13, 1, 1, tzinfo=UTC),
    },
    "observation_receipt": {
        **RECEIPT,
        "receipt_id": 2,
        "event_id": "OBS2",
        "outcome": "duplicate",
        "after_value": 61.9,
    },
    "user_action": {
        **ACTION,
        "action_id": "UA2",
        "action": "reject",
        "target": "P2",
        "reason": "the plan leaves task T2 unassigned",
    },
    "kpi_result": {**KPI, "scope": "first_half"},
    "kpi_task_result": {
        **TASK_RESULT,
        "task_id": "T2",
        "vehicle_id": "V2",
        "task_start_min": 40.0,
        "task_finish_min": 60.0,
        "soc_before_pct": 55.0,
        "soc_after_pct": 45.0,
        "energy_kwh": 8.0,
    },
    "evaluation_job": {
        **JOB,
        "job_id": "J2",
        "seeds": [7],
        "status": "running",
        "lease_until": datetime(2026, 12, 13, 13, 0, tzinfo=UTC),
    },
    "evaluation_trial": {**TRIAL, "policy_id": "fcfs_baseline", "seed": 1},
    "rl_model": {
        **MODEL,
        "model_id": "RL2",
        "algorithm": "a2c",
        "weights_path": "artifacts/a2c-1.pt",
        "weights_hash": ANOTHER_HASH,
    },
}


@pytest.fixture
def loaded(db: Connection) -> Connection:
    """The connection of `db` with every valid row written."""
    for name, rows in VALID.items():
        for row in rows:
            db.execute(insert(TABLES[name]).values(row))
    return db


def test_the_valid_rows_are_accepted(loaded: Connection) -> None:
    for name, rows in VALID.items():
        assert rows_in(loaded, name) == len(rows), name
    assert last_event_number(loaded) == 1


def test_the_rows_the_violations_are_derived_from_are_valid_too(loaded: Connection) -> None:
    for name, row in OTHER.items():
        loaded.execute(insert(TABLES[name]).values(row))
    for name, rows in VALID.items():
        assert rows_in(loaded, name) == len(rows) + 1, name


# --- every constraint rejects a violating row ---------------------------------------------


def duplicate(constraint: str, table: str) -> Case:
    """A row equal to one that is already in the table: it breaks the primary key."""
    return (constraint,), table, VALID[table][0]


def breaking(constraints: str | tuple[str, ...], table: str, **fields: Any) -> Case:
    """The second valid row of `table` with `fields` changed, which breaks `constraints`."""
    named = (constraints,) if isinstance(constraints, str) else constraints
    return named, table, OTHER[table] | fields


def each_below_zero(rule: str, table: str, *columns: str) -> list[Case]:
    """A row per column of a constraint that asks the columns not to be negative."""
    return [breaking(rule, table, **{column: -1.0}) for column in columns]


# One violating row per constraint, as (constraints broken, table, row). A
# constraint with several conditions gets a row per condition worth telling
# apart. `S0`, `R0`, `CFG0`, `P0` and `CMD0` do not exist, so a row that names
# one of them breaks a foreign key and nothing else.
VIOLATIONS: list[Case] = [
    duplicate("pk_config_profile", "config_profile"),
    breaking("ck_config_profile_kind", "config_profile", kind="weights"),
    breaking("ck_config_profile_version_positive", "config_profile", version=0),
    breaking("ck_config_profile_schema_version_not_blank", "config_profile", schema_version=""),
    # sim_run
    duplicate("pk_sim_run", "sim_run"),
    breaking("fk_sim_run_scenario_id_scenario", "sim_run", scenario_id="S0"),
    breaking("fk_sim_run_parent_run_id_sim_run", "sim_run", parent_run_id="R0"),
    breaking("fk_sim_run_config_version_id_config_profile", "sim_run", config_version_id="CFG0"),
    breaking("ck_sim_run_status", "sim_run", status="done"),
    breaking("ck_sim_run_sim_time_non_negative", "sim_run", sim_time_min=-1.0),
    breaking("ck_sim_run_revisions_non_negative", "sim_run", revision=-1),
    breaking("ck_sim_run_revisions_non_negative", "sim_run", last_event_seq=-1),
    breaking("ck_sim_run_speed_positive", "sim_run", speed=0.0),
    breaking("ck_sim_run_input_hash", "sim_run", input_hash="abc"),
    breaking("ck_sim_run_identifiers_not_blank", "sim_run", policy_id=""),
    breaking("ck_sim_run_identifiers_not_blank", "sim_run", algorithm_version=""),
    breaking("ck_sim_run_identifiers_not_blank", "sim_run", code_fingerprint=""),
    # The second run is R2: naming itself as its parent breaks nothing else.
    breaking("ck_sim_run_parent_differs", "sim_run", parent_run_id="R2"),
    # vehicle_state
    duplicate("pk_vehicle_state", "vehicle_state"),
    breaking("fk_vehicle_state_run_id_sim_run", "vehicle_state", run_id="R0"),
    breaking("ck_vehicle_state_activity_not_blank", "vehicle_state", activity=""),
    breaking("ck_vehicle_state_move", "vehicle_state", move_t0=118.0),
    breaking("ck_vehicle_state_move", "vehicle_state", move_t0=125.0, move_t1=123.5),
    breaking("ck_vehicle_state_soc_range", "vehicle_state", soc_pct=100.5),
    breaking("ck_vehicle_state_soc_range", "vehicle_state", soc_pct=-0.1),
    breaking("ck_vehicle_state_free_from_non_negative", "vehicle_state", free_from_min=-1.0),
    breaking("ck_vehicle_state_quality_status", "vehicle_state", quality_status="unknown"),
    breaking("ck_vehicle_state_updated_seq_non_negative", "vehicle_state", updated_seq=-1),
    # vehicle_soc_log
    duplicate("pk_vehicle_soc_log", "vehicle_soc_log"),
    breaking("fk_vehicle_soc_log_run_id_sim_run", "vehicle_soc_log", run_id="R0"),
    breaking("ck_vehicle_soc_log_seq_positive", "vehicle_soc_log", seq=0),
    breaking("ck_vehicle_soc_log_sim_time_non_negative", "vehicle_soc_log", sim_time_min=-1.0),
    breaking("ck_vehicle_soc_log_soc_range", "vehicle_soc_log", soc_pct=100.5),
    # task_state
    duplicate("pk_task_state", "task_state"),
    breaking("fk_task_state_run_id_sim_run", "task_state", run_id="R0"),
    breaking("ck_task_state_status", "task_state", status="done"),
    breaking("ck_task_state_plan_version_positive", "task_state", plan_version=0),
    breaking("ck_task_state_planned_window", "task_state", planned_start_min=120.0),
    breaking("ck_task_state_planned_window", "task_state", planned_finish_min=119.0),
    breaking(
        "ck_task_state_actual_window",
        "task_state",
        actual_start_min=121.6,
        actual_finish_min=121.5,
    ),
    breaking("ck_task_state_actual_window", "task_state", actual_finish_min=121.5),
    breaking("ck_task_state_actual_window", "task_state", actual_start_min=-1.0),
    breaking("ck_task_state_tardiness_non_negative", "task_state", tardiness_min=-0.1),
    # charge_reservation: the valid row keeps C1 from 200 up to 260.
    duplicate("pk_charge_reservation", "charge_reservation"),
    breaking("fk_charge_reservation_run_id_sim_run", "charge_reservation", run_id="R0"),
    breaking(
        "ex_charge_reservation_active_period",
        "charge_reservation",
        reservation_id="RES9",
        charger_id="C1",
        period="[250, 300)",
        status="active",
    ),
    breaking(
        "ex_charge_reservation_active_period",
        "charge_reservation",
        reservation_id="RES9",
        charger_id="C1",
        period="[190, 270)",
        status="active",
    ),
    breaking(
        "ex_charge_reservation_active_period",
        "charge_reservation",
        reservation_id="RES9",
        charger_id="C1",
        period="[210, 220)",
        status="active",
    ),
    breaking("ck_charge_reservation_period", "charge_reservation", period="(200, 260)"),
    breaking("ck_charge_reservation_period", "charge_reservation", period="[200, 260]"),
    breaking("ck_charge_reservation_period", "charge_reservation", period="empty"),
    breaking("ck_charge_reservation_period", "charge_reservation", period="[-10, 20)"),
    breaking("ck_charge_reservation_status", "charge_reservation", status="held"),
    breaking("ck_charge_reservation_energy_non_negative", "charge_reservation", energy_kwh=-1.0),
    breaking("ck_charge_reservation_plan_version_positive", "charge_reservation", plan_version=0),
    # charge_session
    duplicate("pk_charge_session", "charge_session"),
    breaking("fk_charge_session_run_id_sim_run", "charge_session", run_id="R0"),
    breaking("ck_charge_session_order", "charge_session", arrive_min=100.5),
    breaking("ck_charge_session_order", "charge_session", end_min=100.0),
    breaking("ck_charge_session_wait_non_negative", "charge_session", wait_min=-1.0),
    # Both SOC stay in order: the constraint on the gains is not broken too.
    breaking(
        "ck_charge_session_soc_range", "charge_session", soc_before_pct=100.5, soc_after_pct=100.6
    ),
    breaking(
        "ck_charge_session_soc_range", "charge_session", soc_before_pct=-0.1, soc_after_pct=0.5
    ),
    breaking("ck_charge_session_gains", "charge_session", soc_after_pct=30.0),
    breaking("ck_charge_session_gains", "charge_session", energy_kwh=0.0),
    # sim_event. Its primary key and the rule that a number is positive are
    # kept by the trigger before any constraint is reached: see below.
    breaking("fk_sim_event_run_id_sim_run", "sim_event", run_id="R0"),
    breaking("fk_sim_event_command_id_command", "sim_event", command_id="CMD0"),
    breaking("ck_sim_event_sim_time_non_negative", "sim_event", sim_time_min=-1.0),
    breaking("ck_sim_event_type", "sim_event", type="vehicle.teleported"),
    breaking("ck_sim_event_entity_type", "sim_event", entity_type="port"),
    breaking("ck_sim_event_entity_id_not_blank", "sim_event", entity_id=""),
    breaking("ck_sim_event_plan_version_positive", "sim_event", plan_version=0),
    breaking("ck_sim_event_source_not_blank", "sim_event", source=""),
    # sim_snapshot
    duplicate("pk_sim_snapshot", "sim_snapshot"),
    breaking("fk_sim_snapshot_run_id_sim_run", "sim_snapshot", run_id="R0"),
    breaking("ck_sim_snapshot_snapshot_seq_positive", "sim_snapshot", snapshot_seq=0),
    breaking("ck_sim_snapshot_sim_time_non_negative", "sim_snapshot", sim_time_min=-1.0),
    breaking("ck_sim_snapshot_last_event_seq_non_negative", "sim_snapshot", last_event_seq=-1),
    # sim_job. A status that is none of the three ends, with a moment of
    # ending, and a failure kept by a job that did not fail, each break two
    # rules at once; whichever the database names is one of them. The rows
    # that end a job are derived from the second job, which failed and is over.
    duplicate("pk_sim_job", "sim_job"),
    breaking("fk_sim_job_run_id_sim_run", "sim_job", run_id="R0"),
    breaking("fk_sim_job_command_id_command", "sim_job", command_id="CMD0"),
    breaking("ck_sim_job_op", "sim_job", op="run.pause"),
    breaking(("ck_sim_job_status", "ck_sim_job_ended"), "sim_job", status="sent"),
    breaking(("ck_sim_job_failure", "ck_sim_job_failure_says_why"), "sim_job", failure="lost"),
    breaking("ck_sim_job_counts", "sim_job", attempts=-1),
    breaking("ck_sim_job_counts", "sim_job", batches=-1),
    breaking("ck_sim_job_sim_time", "sim_job", sim_time_min=-1.0),
    breaking("ck_sim_job_ended", "sim_job", finished_at=None),
    breaking(("ck_sim_job_ended", "ck_sim_job_failure_says_why"), "sim_job", status="running"),
    breaking("ck_sim_job_failure_says_why", "sim_job", error=None),
    breaking("ck_sim_job_failure_says_why", "sim_job", status="completed"),
    breaking("ck_sim_job_failure_says_why", "sim_job", failure=None),
    # plan
    duplicate("pk_plan", "plan"),
    breaking("fk_plan_run_id_sim_run", "plan", run_id="R0"),
    breaking("uq_plan_run_id_plan_version", "plan", run_id=R, plan_version=2),
    breaking("ck_plan_plan_version_positive", "plan", plan_version=0),
    breaking("ck_plan_base_revision_non_negative", "plan", base_revision=-1),
    breaking("ck_plan_policy_not_blank", "plan", policy_id=""),
    breaking("ck_plan_status", "plan", status="done"),
    # dispatch_decision
    duplicate("pk_dispatch_decision", "dispatch_decision"),
    breaking("fk_dispatch_decision_run_id_sim_run", "dispatch_decision", run_id="R0"),
    breaking("fk_dispatch_decision_plan_id_plan", "dispatch_decision", plan_id="P0"),
    breaking("ck_dispatch_decision_decision_seq_positive", "dispatch_decision", decision_seq=0),
    breaking("ck_dispatch_decision_sim_time_non_negative", "dispatch_decision", sim_time_min=-1.0),
    breaking("ck_dispatch_decision_cause_not_blank", "dispatch_decision", trigger=""),
    breaking("ck_dispatch_decision_cause_not_blank", "dispatch_decision", action_type=""),
    breaking("ck_dispatch_decision_rationale_not_blank", "dispatch_decision", rationale=""),
    breaking("ck_dispatch_decision_compute_ms_non_negative", "dispatch_decision", compute_ms=-1.0),
    breaking("ck_dispatch_decision_inputs_hash", "dispatch_decision", inputs_hash="abc"),
    # command
    duplicate("pk_command", "command"),
    breaking("fk_command_run_id_sim_run", "command", run_id="R0"),
    breaking("ck_command_actor_not_blank", "command", actor=""),
    breaking("ck_command_expected_revision_non_negative", "command", expected_revision=-1),
    breaking("ck_command_status", "command", status="sent"),
    # command_outbox: the first command has its row, the second has none yet.
    breaking("pk_command_outbox", "command_outbox", outbox_id=1),
    breaking("uq_command_outbox_command_id", "command_outbox", command_id="CMD1"),
    breaking("fk_command_outbox_command_id_command", "command_outbox", command_id="CMD0"),
    breaking("ck_command_outbox_status", "command_outbox", status="sent"),
    breaking("ck_command_outbox_attempts_non_negative", "command_outbox", attempts=-1),
    # observation_receipt
    breaking("pk_observation_receipt", "observation_receipt", receipt_id=1),
    breaking("fk_observation_receipt_run_id_sim_run", "observation_receipt", run_id="R0"),
    breaking("ck_observation_receipt_identifiers_not_blank", "observation_receipt", source=""),
    breaking("ck_observation_receipt_identifiers_not_blank", "observation_receipt", event_id=""),
    breaking("ck_observation_receipt_identifiers_not_blank", "observation_receipt", entity_id=""),
    breaking("ck_observation_receipt_identifiers_not_blank", "observation_receipt", field=""),
    breaking("ck_observation_receipt_outcome", "observation_receipt", outcome="lost"),
    # user_action
    duplicate("pk_user_action", "user_action"),
    breaking("fk_user_action_run_id_sim_run", "user_action", run_id="R0"),
    breaking("ck_user_action_identifiers_not_blank", "user_action", actor=""),
    breaking("ck_user_action_identifiers_not_blank", "user_action", target=""),
    breaking("ck_user_action_action", "user_action", action="undo"),
    # The second user action is a refusal with its reason.
    breaking("ck_user_action_reject_has_reason", "user_action", reason=None),
    # kpi_result
    duplicate("pk_kpi_result", "kpi_result"),
    breaking("fk_kpi_result_run_id_sim_run", "kpi_result", run_id="R0"),
    breaking("ck_kpi_result_scope_not_blank", "kpi_result", scope=""),
    # The three counts of tasks stay in order, so that the constraint on it is
    # not broken too.
    breaking(
        "ck_kpi_result_counts_non_negative",
        "kpi_result",
        task_count=-1,
        completed_tasks=-1,
        on_time_tasks=-1,
    ),
    *each_below_zero(
        "ck_kpi_result_counts_non_negative", "kpi_result", "charging_sessions", "reserve_violations"
    ),
    breaking("ck_kpi_result_completed_within_tasks", "kpi_result", completed_tasks=41),
    breaking("ck_kpi_result_completed_within_tasks", "kpi_result", on_time_tasks=41),
    breaking("ck_kpi_result_rates", "kpi_result", completion_rate_pct=100.5),
    breaking("ck_kpi_result_rates", "kpi_result", completion_rate_pct=-0.5),
    breaking("ck_kpi_result_rates", "kpi_result", on_time_completion_rate_pct=100.5),
    breaking("ck_kpi_result_rates", "kpi_result", on_time_completion_rate_pct=-0.5),
    *each_below_zero(
        "ck_kpi_result_measures_non_negative",
        "kpi_result",
        "mean_tardiness_min",
        "p90_tardiness_min",
        "mean_charge_wait_min_per_session",
        "total_charge_queue_min",
        "total_energy_used_kwh",
        "energy_per_completed_task_kwh",
        "total_charge_delivered_kwh",
    ),
    *each_below_zero(
        "ck_kpi_result_added_measures",
        "kpi_result",
        "unassigned_tasks",
        "energy_cost",
        "peak_charge_power_kw",
        "vehicle_utilization_pct",
        "quality_handling_rate_pct",
        "replan_latency_p50_ms",
        "replan_latency_p95_ms",
        "replan_latency_max_ms",
    ),
    breaking("ck_kpi_result_added_measures", "kpi_result", vehicle_utilization_pct=100.5),
    breaking("ck_kpi_result_added_measures", "kpi_result", quality_handling_rate_pct=100.5),
    # kpi_task_result
    duplicate("pk_kpi_task_result", "kpi_task_result"),
    breaking("fk_kpi_task_result_run_id_sim_run", "kpi_task_result", run_id="R0"),
    breaking("ck_kpi_task_result_status", "kpi_task_result", status="done"),
    breaking("ck_kpi_task_result_window", "kpi_task_result", deadline_min=0.374),
    breaking("ck_kpi_task_result_window", "kpi_task_result", release_min=-0.1),
    breaking("ck_kpi_task_result_times", "kpi_task_result", task_finish_min=None),
    breaking("ck_kpi_task_result_times", "kpi_task_result", task_finish_min=39.0),
    breaking("ck_kpi_task_result_times", "kpi_task_result", task_start_min=-1.0),
    breaking("ck_kpi_task_result_tardiness_non_negative", "kpi_task_result", tardiness_min=-0.1),
    *each_below_zero(
        "ck_kpi_task_result_measures_non_negative",
        "kpi_task_result",
        "charge_wait_min",
        "charge_kwh",
        "energy_kwh",
        "empty_distance_km",
    ),
    breaking("ck_kpi_task_result_soc_range", "kpi_task_result", soc_before_pct=100.5),
    breaking("ck_kpi_task_result_soc_range", "kpi_task_result", soc_after_pct=-0.1),
    # evaluation_job
    duplicate("pk_evaluation_job", "evaluation_job"),
    breaking("ck_evaluation_job_suite_not_blank", "evaluation_job", suite=""),
    breaking("ck_evaluation_job_status", "evaluation_job", status="done"),
    # evaluation_trial
    duplicate("pk_evaluation_trial", "evaluation_trial"),
    breaking("fk_evaluation_trial_job_id_evaluation_job", "evaluation_trial", job_id="J0"),
    breaking("fk_evaluation_trial_scenario_id_scenario", "evaluation_trial", scenario_id="S0"),
    breaking("ck_evaluation_trial_policy_not_blank", "evaluation_trial", policy_id=""),
    # rl_model
    duplicate("pk_rl_model", "rl_model"),
    breaking("ck_rl_model_identifiers_not_blank", "rl_model", algorithm=""),
    breaking("ck_rl_model_identifiers_not_blank", "rl_model", weights_path=""),
    breaking("ck_rl_model_identifiers_not_blank", "rl_model", obs_schema_version=""),
    breaking("ck_rl_model_weights_hash", "rl_model", weights_hash="abc"),
]

# The constraints no row can break while the trigger stands. The trigger on
# sim_event refuses an event whose number is not above the last one of its run
# before any constraint of the table is checked (see REFUSED), and that is every
# event with the number of one already recorded and every number below one.
CANNOT_BE_VIOLATED = {"pk_sim_event", "ck_sim_event_seq_positive"}


# A constraint with several conditions has several rows, so the id carries a number.
VIOLATION_IDS = [f"{violation[0][0]}_{index}" for index, violation in enumerate(VIOLATIONS)]


@pytest.mark.parametrize(("constraints", "table", "row"), VIOLATIONS, ids=VIOLATION_IDS)
def test_a_row_that_breaks_a_constraint_is_rejected(
    loaded: Connection, constraints: tuple[str, ...], table: str, row: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(insert(TABLES[table]).values(row))
    assert broken(refused.value) in constraints


# --- what the triggers refuse -------------------------------------------------------------

# The rules the triggers keep, each under a name in the style of the CHECK
# constraints, and the triggers that keep it.
TRIGGER_RULES = {
    "ck_sim_event_seq_increases": ("sim_event_seq_increases",),
    "ck_sim_event_append_only": ("sim_event_append_only", "sim_event_not_truncated"),
    "ck_config_profile_append_only": ("config_profile_append_only", "config_profile_not_truncated"),
}


def event(number: int, run_id: str = R) -> dict[str, Any]:
    """An event of the run `run_id` with the number `number`."""
    return EVENT | {"seq": number, "run_id": run_id}


def change_an_event(db: Connection) -> None:
    db.execute(text("UPDATE sim_event SET payload = '{\"v\": 2}' WHERE run_id = 'R1'"))


def remove_an_event(db: Connection) -> None:
    db.execute(text("DELETE FROM sim_event WHERE run_id = 'R1'"))


def truncate_events(db: Connection) -> None:
    db.execute(text("TRUNCATE sim_event"))


def repeat_the_number_of_an_event(db: Connection) -> None:
    db.execute(insert(SIM_EVENT).values(event(1)))


def write_a_number_below_the_highest(db: Connection) -> None:
    db.execute(insert(SIM_EVENT), [event(2), event(3)])
    db.execute(insert(SIM_EVENT).values(event(2)))


def change_a_configuration(db: Connection) -> None:
    db.execute(text("UPDATE config_profile SET version = 2"))


def remove_a_configuration(db: Connection) -> None:
    db.execute(text("DELETE FROM config_profile"))


def truncate_configurations(db: Connection) -> None:
    # Without CASCADE PostgreSQL refuses it, because other tables refer to the
    # configurations; with CASCADE the trigger is what refuses.
    db.execute(text("TRUNCATE config_profile CASCADE"))


@dataclass(frozen=True)
class Refusal:
    """A statement, and the rule of a trigger that refuses it."""

    name: str
    rule: str
    statement: Callable[[Connection], Any]


REFUSED = [
    Refusal("event_changed", "ck_sim_event_append_only", change_an_event),
    Refusal("event_removed", "ck_sim_event_append_only", remove_an_event),
    Refusal("events_truncated", "ck_sim_event_append_only", truncate_events),
    Refusal("event_number_repeated", "ck_sim_event_seq_increases", repeat_the_number_of_an_event),
    Refusal(
        "event_number_below_the_highest",
        "ck_sim_event_seq_increases",
        write_a_number_below_the_highest,
    ),
    Refusal("configuration_changed", "ck_config_profile_append_only", change_a_configuration),
    Refusal("configuration_removed", "ck_config_profile_append_only", remove_a_configuration),
    Refusal("configurations_truncated", "ck_config_profile_append_only", truncate_configurations),
]


@pytest.mark.parametrize("refusal", REFUSED, ids=[refusal.name for refusal in REFUSED])
def test_what_a_trigger_refuses_leaves_nothing_behind(loaded: Connection, refusal: Refusal) -> None:
    with pytest.raises(IntegrityError) as caught, loaded.begin_nested():
        refusal.statement(loaded)
    assert broken(caught.value) == refusal.rule
    # A refusal undoes the whole statement, the rows a batch wrote before it too.
    for name, rows in VALID.items():
        assert rows_in(loaded, name) == len(rows), name
    assert last_event_number(loaded) == 1


# --- the rules the triggers keep, and what they allow -------------------------------------


def event_numbers(connection: Connection, run_id: str = R) -> list[int]:
    """The numbers of the events of a run, in their order."""
    numbers = connection.execute(
        select(SIM_EVENT.c.seq).where(SIM_EVENT.c.run_id == run_id).order_by(SIM_EVENT.c.seq)
    )
    return list(numbers.scalars())


def last_event_number(connection: Connection, run_id: str = R) -> int:
    number = connection.execute(
        text("SELECT last_event_seq FROM sim_run WHERE run_id = :run"), {"run": run_id}
    )
    return number.scalar_one()


def test_a_batch_whose_numbers_go_down_is_refused_as_a_whole(loaded: Connection) -> None:
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(insert(SIM_EVENT), [event(3), event(2)])
    assert broken(refused.value) == "ck_sim_event_seq_increases"
    assert event_numbers(loaded) == [1]
    assert last_event_number(loaded) == 1


def test_a_batch_whose_numbers_go_up_is_accepted_and_counted(loaded: Connection) -> None:
    loaded.execute(insert(SIM_EVENT), [event(2), event(3), event(4)])
    assert event_numbers(loaded) == [1, 2, 3, 4]
    assert last_event_number(loaded) == 4


def test_the_numbers_of_two_runs_are_kept_apart(loaded: Connection) -> None:
    loaded.execute(insert(TABLES["sim_run"]).values(OTHER["sim_run"]))
    loaded.execute(insert(SIM_EVENT).values(EVENT | {"run_id": "R2"}))
    assert event_numbers(loaded) == [1]
    assert last_event_number(loaded) == 1
    numbers = loaded.execute(select(SIM_EVENT.c.seq).where(SIM_EVENT.c.run_id == "R2"))
    assert list(numbers.scalars()) == [1]


@pytest.mark.parametrize("kind", EVENT_TYPES)
def test_every_type_of_the_event_catalog_can_be_recorded(loaded: Connection, kind: str) -> None:
    subject = EVENT_INFO[kind].subject
    loaded.execute(insert(SIM_EVENT).values(event(2) | {"type": kind, "entity_type": subject}))
    assert event_numbers(loaded) == [1, 2]


def test_a_period_comes_back_as_it_was_written(loaded: Connection) -> None:
    period = loaded.execute(select(RESERVATIONS.c.period)).scalar_one()
    assert period == Range(Decimal("200"), Decimal("260"), bounds="[)")


def active(reservation_id: str, charger_id: str, period: str, **fields: Any) -> dict[str, Any]:
    """A reservation on `charger_id` over `period`, active unless `fields` say else."""
    return (
        RESERVATION
        | {
            "reservation_id": reservation_id,
            "charger_id": charger_id,
            "period": period,
            "status": "active",
        }
        | fields
    )


def test_reservations_that_only_touch_do_not_overlap(loaded: Connection) -> None:
    # The valid reservation keeps C1 from 200 up to, not including, 260.
    loaded.execute(insert(RESERVATIONS).values(active("RES9", "C1", "[260, 300)")))
    loaded.execute(insert(RESERVATIONS).values(active("RES8", "C1", "[100, 200)")))
    assert rows_in(loaded, "charge_reservation") == 3


def test_a_reservation_that_is_no_longer_active_keeps_nothing(loaded: Connection) -> None:
    for status in ("completed", "cancelled"):
        loaded.execute(
            insert(RESERVATIONS).values(active(f"RES-{status}", "C1", "[200, 260)", status=status))
        )
    assert rows_in(loaded, "charge_reservation") == 3


def test_reservations_of_another_charger_or_run_keep_nothing(loaded: Connection) -> None:
    loaded.execute(insert(RESERVATIONS).values(active("RES9", "C2", "[200, 260)")))
    loaded.execute(insert(TABLES["sim_run"]).values(OTHER["sim_run"]))
    loaded.execute(insert(RESERVATIONS).values(active("RES8", "C1", "[200, 260)", run_id="R2")))
    assert rows_in(loaded, "charge_reservation") == 3


# --- the indexes --------------------------------------------------------------------------


def index_of(connection: Connection, table: str, name: str) -> ReflectedIndex:
    """An index of `table` as the database describes it, by name."""
    return {index["name"]: index for index in inspect(connection).get_indexes(table)}[name]


def test_the_events_are_indexed_by_the_time_of_the_shift(db: Connection) -> None:
    index = index_of(db, "sim_event", "ix_sim_event_run_id_sim_time_min")
    assert index["column_names"] == ["run_id", "sim_time_min"]
    assert index.get("dialect_options", {}).get("postgresql_using") == "brin"


def test_the_index_of_the_jobs_covers_the_jobs_that_are_queued(db: Connection) -> None:
    index = index_of(db, "sim_job", "ix_sim_job_status_created_at")
    assert index["column_names"] == ["status", "created_at"]
    assert "status = 'queued'" in index.get("dialect_options", {}).get("postgresql_where", "")


def test_the_index_of_the_outbox_covers_the_commands_that_are_queued(db: Connection) -> None:
    index = index_of(db, "command_outbox", "ix_command_outbox_available_at")
    assert index["column_names"] == ["available_at"]
    assert "status = 'queued'" in index.get("dialect_options", {}).get("postgresql_where", "")


def test_the_receipts_are_indexed_by_run_source_and_event(db: Connection) -> None:
    index = index_of(db, "observation_receipt", "ix_observation_receipt_run_source_event")
    assert index["column_names"] == ["run_id", "source", "event_id"]


# --- what goes with a run, and what is not removed ----------------------------------------

# The tables whose rows go when the run goes. `command_outbox` has no run of its
# own: its row goes with its command. The events go with their run as well, but
# they are never removed, so a run that has recorded events stays.
GOES_WITH_THE_RUN = (
    "vehicle_state",
    "vehicle_soc_log",
    "task_state",
    "charge_reservation",
    "charge_session",
    "sim_snapshot",
    "plan",
    "dispatch_decision",
    "command",
    "command_outbox",
    "sim_job",
    "observation_receipt",
    "user_action",
    "kpi_result",
    "kpi_task_result",
)

# What the keys of a row that are not of the run become for a row of another run.
OWN_KEYS = {
    "charge_reservation": {"reservation_id": "RES9"},
    "plan": {"plan_id": "P9"},
    "command": {"command_id": "CMD9"},
    "command_outbox": {"outbox_id": 9, "command_id": "CMD9"},
    "sim_job": {"job_id": "SJ9"},
    "observation_receipt": {"receipt_id": 9},
    "user_action": {"action_id": "UA9"},
}


@pytest.mark.parametrize("table", GOES_WITH_THE_RUN)
def test_deleting_a_run_takes_what_belongs_to_it(loaded: Connection, table: str) -> None:
    loaded.execute(insert(TABLES["sim_run"]).values(RUN | {"run_id": "R9"}))
    if table == "command_outbox":
        loaded.execute(
            insert(TABLES["command"]).values(COMMAND | {"run_id": "R9", "command_id": "CMD9"})
        )
    row = VALID[table][0] | OWN_KEYS.get(table, {})
    if "run_id" in row:
        row["run_id"] = "R9"
    loaded.execute(insert(TABLES[table]).values(row))

    run = TABLES["sim_run"]
    loaded.execute(delete(run).where(run.c.run_id == "R9"))

    assert rows_in(loaded, table) == len(VALID[table])
    assert rows_in(loaded, "sim_run") == 1


def test_a_run_that_has_recorded_events_is_not_removed(loaded: Connection) -> None:
    run = TABLES["sim_run"]
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(delete(run).where(run.c.run_id == R))
    assert broken(refused.value) == "ck_sim_event_append_only"
    assert rows_in(loaded, "sim_run") == 1
    assert event_numbers(loaded) == [1]


def test_a_scenario_that_a_run_names_is_not_removed(loaded: Connection) -> None:
    scenario = TABLES["scenario"]
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(delete(scenario).where(scenario.c.scenario_id == S))
    assert broken(refused.value) == "fk_sim_run_scenario_id_scenario"


def test_a_plan_that_a_decision_refers_to_is_not_removed(loaded: Connection) -> None:
    plan = TABLES["plan"]
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(delete(plan).where(plan.c.plan_id == "P1"))
    assert broken(refused.value) == "fk_dispatch_decision_plan_id_plan"


def test_a_command_that_led_to_an_event_is_not_removed(loaded: Connection) -> None:
    loaded.execute(insert(SIM_EVENT).values(event(2) | {"command_id": "CMD1"}))
    command = TABLES["command"]
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(delete(command).where(command.c.command_id == "CMD1"))
    assert broken(refused.value) == "fk_sim_event_command_id_command"


def test_a_command_that_asked_for_a_job_is_not_removed(loaded: Connection) -> None:
    loaded.execute(insert(TABLES["sim_job"]).values(OTHER["sim_job"]))
    command = TABLES["command"]
    with pytest.raises(IntegrityError) as refused, loaded.begin_nested():
        loaded.execute(delete(command).where(command.c.command_id == "CMD1"))
    assert broken(refused.value) == "fk_sim_job_command_id_command"


def test_deleting_a_command_takes_its_delivery(loaded: Connection) -> None:
    command = TABLES["command"]
    loaded.execute(delete(command).where(command.c.command_id == "CMD1"))
    assert rows_in(loaded, "command") == 1
    assert rows_in(loaded, "command_outbox") == 0


def test_deleting_an_evaluation_job_takes_its_trials(loaded: Connection) -> None:
    job = TABLES["evaluation_job"]
    loaded.execute(delete(job).where(job.c.job_id == "J1"))
    assert rows_in(loaded, "evaluation_trial") == 0


# --- two writers at once ------------------------------------------------------------------


@contextmanager
def writer(schema: Engine) -> Iterator[Connection]:
    """A connection of its own, with what it wrote undone when the block ends."""
    connection = schema.connect()
    try:
        # A statement that waits for another writer ends by itself if that one never ends.
        connection.execute(text("SET statement_timeout = '15s'"))
        yield connection
    finally:
        if connection.in_transaction():
            connection.rollback()
        connection.close()


def commit(schema: Engine, *rows: tuple[str, dict[str, Any]]) -> None:
    """Write rows so that every connection sees them."""
    with schema.begin() as connection:
        for table, row in rows:
            connection.execute(insert(TABLES[table]).values(row))


def in_parallel(
    connection: Connection, statement: Executable
) -> Callable[[], BaseException | None]:
    """Run `statement` on `connection` in a thread of its own.

    The returned callable waits for the statement to end and gives the error it
    ended with, or None when it went through.
    """
    running = in_a_thread(lambda: connection.execute(statement))

    def ended() -> BaseException | None:
        try:
            running.ended()
        except Exception as error:
            return error
        return None

    return ended


@pytest.fixture(scope="module")
def scenario_written(schema: Engine) -> None:
    """The scenario of the run, written once for the tests of two writers at once.

    What they commit stays in the database until the session ends, because a
    row that has been committed cannot be taken back by the test: so the
    scenario is written once, and every test works on a run of its own.
    """
    commit(schema, ("scenario", SCENARIO))


def test_two_writers_cannot_keep_one_charger_for_overlapping_periods(
    schema: Engine, scenario_written: None
) -> None:
    reserved = "R-RESERVED"
    commit(schema, ("sim_run", RUN | {"run_id": reserved, "config_version_id": None}))
    with writer(schema) as first, writer(schema) as second:
        first.execute(
            insert(RESERVATIONS).values(active("RES-A", "C9", "[100, 200)", run_id=reserved))
        )
        second_writes = in_parallel(
            second,
            insert(RESERVATIONS).values(active("RES-B", "C9", "[150, 250)", run_id=reserved)),
        )
        wait_until_a_writer_waits(schema)  # the first writer has not committed yet
        first.commit()
        error = second_writes()

    assert isinstance(error, IntegrityError), error
    assert broken(error) == "ex_charge_reservation_active_period"
    with schema.connect() as reader:
        kept = reader.execute(select(RESERVATIONS.c.reservation_id)).scalars()
        assert set(kept) == {"RES-A"}


def test_two_writers_cannot_record_the_same_event_number(
    schema: Engine, scenario_written: None
) -> None:
    same = "R-SAME-NUMBER"
    commit(schema, ("sim_run", RUN | {"run_id": same, "config_version_id": None}))
    with writer(schema) as first, writer(schema) as second:
        first.execute(insert(SIM_EVENT).values(event(1, same)))
        first.commit()
        first.execute(insert(SIM_EVENT).values(event(2, same)))  # written, not committed
        second_writes = in_parallel(second, insert(SIM_EVENT).values(event(2, same)))
        wait_until_a_writer_waits(schema)
        first.commit()
        error = second_writes()

    assert isinstance(error, IntegrityError), error
    assert broken(error) == "ck_sim_event_seq_increases"
    with schema.connect() as reader:
        assert event_numbers(reader, same) == [1, 2]
        assert last_event_number(reader, same) == 2


def test_a_second_writer_waits_for_the_first_and_then_records_the_next_event(
    schema: Engine, scenario_written: None
) -> None:
    following = "R-FOLLOWING-NUMBER"
    commit(schema, ("sim_run", RUN | {"run_id": following, "config_version_id": None}))
    with writer(schema) as first, writer(schema) as second:
        first.execute(insert(SIM_EVENT).values(event(1, following)))
        first.commit()
        first.execute(insert(SIM_EVENT).values(event(2, following)))  # not committed
        second_writes = in_parallel(second, insert(SIM_EVENT).values(event(3, following)))
        wait_until_a_writer_waits(schema)
        first.commit()
        assert second_writes() is None
        second.commit()

    with schema.connect() as reader:
        assert event_numbers(reader, following) == [1, 2, 3]
        assert last_event_number(reader, following) == 3
