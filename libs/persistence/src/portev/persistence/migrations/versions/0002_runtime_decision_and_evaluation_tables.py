"""The tables of groups B, C and D: runs, decisions, configuration, evaluation

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-13

Twenty tables, in the order of the design: what a run holds (B), what was
planned, commanded and observed (C), and the configuration versions, the KPI
and the evaluation (D). The key that `tariff_period` has owed `config_profile`
since migration 0001 is added here too.

Two rules are kept by triggers, each refusing under a name in the style of the
CHECK constraints (docs/adr/0011):

- `sim_event`: the sequence number of an event is greater than every number
  its run already has, and a row is never changed or removed.
- `config_profile`: a row is never changed or removed.

`btree_gist` is created here when the database does not have it: the
reservation periods are a range type and the exclusion constraint that keeps
the active ones of one charger apart needs it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The exclusion constraint of the reservations compares text columns inside
    # a GiST index. The image of the stack creates the extension for the
    # database it makes first; a database made otherwise does not have it.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    # config_profile
    op.create_table(
        "config_profile",
        sa.Column("config_version_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_version", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("config_version_id", name=op.f("pk_config_profile")),
        sa.CheckConstraint(
            "kind IN ('objective_weights', 'solver')",
            name=op.f("ck_config_profile_kind"),
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_config_profile_version_positive")),
        sa.CheckConstraint(
            "schema_version <> ''",
            name=op.f("ck_config_profile_schema_version_not_blank"),
        ),
    )

    # sim_run
    op.create_table(
        "sim_run",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("parent_run_id", sa.Text(), nullable=True),
        sa.Column("policy_id", sa.Text(), nullable=False),
        sa.Column("algorithm_version", sa.Text(), nullable=False),
        sa.Column("config_version_id", sa.Text(), nullable=True),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("speed", sa.Double(), nullable=False),
        sa.Column("running", sa.Boolean(), nullable=False),
        sa.Column("input_hash", sa.Text(), nullable=False),
        sa.Column("code_fingerprint", sa.Text(), nullable=False),
        sa.Column("last_event_seq", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_sim_run")),
        sa.CheckConstraint(
            "status IN ('created', 'running', 'paused', 'finished', 'failed', 'cancelled')",
            name=op.f("ck_sim_run_status"),
        ),
        sa.CheckConstraint("sim_time_min >= 0", name=op.f("ck_sim_run_sim_time_non_negative")),
        sa.CheckConstraint(
            "revision >= 0 AND last_event_seq >= 0",
            name=op.f("ck_sim_run_revisions_non_negative"),
        ),
        sa.CheckConstraint("speed > 0", name=op.f("ck_sim_run_speed_positive")),
        sa.CheckConstraint("input_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_sim_run_input_hash")),
        sa.CheckConstraint(
            "policy_id <> '' AND algorithm_version <> '' AND code_fingerprint <> ''",
            name=op.f("ck_sim_run_identifiers_not_blank"),
        ),
        sa.CheckConstraint(
            "parent_run_id IS NULL OR parent_run_id <> run_id",
            name=op.f("ck_sim_run_parent_differs"),
        ),
        sa.ForeignKeyConstraint(
            ["config_version_id"],
            ["config_profile.config_version_id"],
            name=op.f("fk_sim_run_config_version_id_config_profile"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_run_id"], ["sim_run.run_id"], name=op.f("fk_sim_run_parent_run_id_sim_run")
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"], ["scenario.scenario_id"], name=op.f("fk_sim_run_scenario_id_scenario")
        ),
    )

    # vehicle_state
    op.create_table(
        "vehicle_state",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=True),
        sa.Column("activity", sa.Text(), nullable=False),
        sa.Column("current_task_id", sa.Text(), nullable=True),
        sa.Column("target_node", sa.Text(), nullable=True),
        sa.Column("path", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("move_t0", sa.Double(), nullable=True),
        sa.Column("move_t1", sa.Double(), nullable=True),
        sa.Column("soc_pct", sa.Double(), nullable=False),
        sa.Column("free_from_min", sa.Double(), nullable=False),
        sa.Column("quality_status", sa.Text(), nullable=False),
        sa.Column("updated_seq", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "vehicle_id", name=op.f("pk_vehicle_state")),
        sa.CheckConstraint("activity <> ''", name=op.f("ck_vehicle_state_activity_not_blank")),
        sa.CheckConstraint(
            "(move_t0 IS NULL AND move_t1 IS NULL) OR (move_t0 IS NOT NULL AND "
            "move_t1 IS NOT NULL AND move_t0 <= move_t1)",
            name=op.f("ck_vehicle_state_move"),
        ),
        sa.CheckConstraint(
            "soc_pct >= 0 AND soc_pct <= 100",
            name=op.f("ck_vehicle_state_soc_range"),
        ),
        sa.CheckConstraint(
            "free_from_min >= 0",
            name=op.f("ck_vehicle_state_free_from_non_negative"),
        ),
        sa.CheckConstraint(
            "quality_status IN ('valid', 'missing_soc', 'soc_outlier', 'stale')",
            name=op.f("ck_vehicle_state_quality_status"),
        ),
        sa.CheckConstraint(
            "updated_seq >= 0",
            name=op.f("ck_vehicle_state_updated_seq_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_vehicle_state_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # vehicle_soc_log
    op.create_table(
        "vehicle_soc_log",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column("soc_pct", sa.Double(), nullable=False),
        sa.Column("energy_delta_kwh", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "vehicle_id", name=op.f("pk_vehicle_soc_log")),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_vehicle_soc_log_seq_positive")),
        sa.CheckConstraint(
            "sim_time_min >= 0",
            name=op.f("ck_vehicle_soc_log_sim_time_non_negative"),
        ),
        sa.CheckConstraint(
            "soc_pct >= 0 AND soc_pct <= 100",
            name=op.f("ck_vehicle_soc_log_soc_range"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_vehicle_soc_log_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # task_state
    op.create_table(
        "task_state",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=True),
        sa.Column("planned_start_min", sa.Double(), nullable=True),
        sa.Column("planned_finish_min", sa.Double(), nullable=True),
        sa.Column("actual_start_min", sa.Double(), nullable=True),
        sa.Column("actual_finish_min", sa.Double(), nullable=True),
        sa.Column("tardiness_min", sa.Double(), nullable=True),
        sa.Column("on_time", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("run_id", "task_id", name=op.f("pk_task_state")),
        sa.CheckConstraint(
            "status IN ('pending', 'released', 'assigned', 'started', 'completed', "
            "'completed_after_shift', 'unassigned_no_feasible_vehicle', 'cancelled')",
            name=op.f("ck_task_state_status"),
        ),
        sa.CheckConstraint(
            "(plan_version IS NULL OR plan_version >= 1)",
            name=op.f("ck_task_state_plan_version_positive"),
        ),
        sa.CheckConstraint(
            "((planned_start_min IS NULL) = (planned_finish_min IS NULL)) AND "
            "planned_start_min >= 0 AND "
            "(planned_start_min IS NULL OR planned_start_min <= planned_finish_min)",
            name=op.f("ck_task_state_planned_window"),
        ),
        sa.CheckConstraint(
            "((actual_start_min IS NULL) = (actual_finish_min IS NULL)) AND "
            "actual_start_min >= 0 AND "
            "(actual_start_min IS NULL OR actual_start_min <= actual_finish_min)",
            name=op.f("ck_task_state_actual_window"),
        ),
        sa.CheckConstraint(
            "(tardiness_min IS NULL OR tardiness_min >= 0)",
            name=op.f("ck_task_state_tardiness_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_task_state_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # charge_reservation
    op.create_table(
        "charge_reservation",
        sa.Column("reservation_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=False),
        sa.Column("charger_id", sa.Text(), nullable=False),
        sa.Column("period", postgresql.NUMRANGE(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("energy_kwh", sa.Double(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("reservation_id", name=op.f("pk_charge_reservation")),
        postgresql.ExcludeConstraint(
            (sa.text("run_id"), "="),
            (sa.text("charger_id"), "="),
            (sa.text("period"), "&&"),
            where=sa.text("status = 'active'"),
            using="gist",
            name=op.f("ex_charge_reservation_active_period"),
        ),
        sa.CheckConstraint(
            "lower_inc(period) AND NOT upper_inc(period) AND NOT isempty(period) AND "
            "lower(period) >= 0",
            name=op.f("ck_charge_reservation_period"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'completed', 'cancelled')",
            name=op.f("ck_charge_reservation_status"),
        ),
        sa.CheckConstraint(
            "energy_kwh >= 0",
            name=op.f("ck_charge_reservation_energy_non_negative"),
        ),
        sa.CheckConstraint(
            "plan_version >= 1",
            name=op.f("ck_charge_reservation_plan_version_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_charge_reservation_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # charge_session
    op.create_table(
        "charge_session",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=False),
        sa.Column("charger_id", sa.Text(), nullable=False),
        sa.Column("arrive_min", sa.Double(), nullable=False),
        sa.Column("start_min", sa.Double(), nullable=False),
        sa.Column("end_min", sa.Double(), nullable=False),
        sa.Column("wait_min", sa.Double(), nullable=False),
        sa.Column("energy_kwh", sa.Double(), nullable=False),
        sa.Column("soc_before_pct", sa.Double(), nullable=False),
        sa.Column("soc_after_pct", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "session_id", name=op.f("pk_charge_session")),
        sa.CheckConstraint(
            "arrive_min >= 0 AND arrive_min <= start_min AND start_min < end_min",
            name=op.f("ck_charge_session_order"),
        ),
        sa.CheckConstraint("wait_min >= 0", name=op.f("ck_charge_session_wait_non_negative")),
        sa.CheckConstraint(
            "soc_before_pct >= 0 AND soc_before_pct <= 100 AND soc_after_pct >= 0 AND "
            "soc_after_pct <= 100",
            name=op.f("ck_charge_session_soc_range"),
        ),
        sa.CheckConstraint(
            "soc_after_pct > soc_before_pct AND energy_kwh > 0",
            name=op.f("ck_charge_session_gains"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_charge_session_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # command
    op.create_table(
        "command",
        sa.Column("command_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("expected_revision", sa.Integer(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("command_id", name=op.f("pk_command")),
        sa.CheckConstraint("actor <> ''", name=op.f("ck_command_actor_not_blank")),
        sa.CheckConstraint(
            "expected_revision >= 0",
            name=op.f("ck_command_expected_revision_non_negative"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'acknowledged', 'rejected', 'failed')",
            name=op.f("ck_command_status"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_command_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # command_outbox
    op.create_table(
        "command_outbox",
        sa.Column("outbox_id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("command_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("outbox_id", name=op.f("pk_command_outbox")),
        sa.UniqueConstraint("command_id", name=op.f("uq_command_outbox_command_id")),
        sa.CheckConstraint(
            "status IN ('queued', 'delivered', 'rejected', 'failed')",
            name=op.f("ck_command_outbox_status"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_command_outbox_attempts_non_negative")),
        sa.ForeignKeyConstraint(
            ["command_id"],
            ["command.command_id"],
            name=op.f("fk_command_outbox_command_id_command"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_command_outbox_available_at",
        "command_outbox",
        ["available_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )

    # sim_event
    op.create_table(
        "sim_event",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=True),
        sa.Column("command_id", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "seq", name=op.f("pk_sim_event")),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_sim_event_seq_positive")),
        sa.CheckConstraint("sim_time_min >= 0", name=op.f("ck_sim_event_sim_time_non_negative")),
        sa.CheckConstraint(
            "type IN ('run.started', 'run.paused', 'run.resumed', 'run.finished', "
            "'task.released', 'task.assigned', 'task.started', 'task.completed', "
            "'task.unassigned', 'vehicle.departed', 'vehicle.arrived', 'vehicle.idle', "
            "'vehicle.delayed', 'charge.queued', 'charge.started', 'charge.ended', "
            "'charge.cancelled', 'charger.outage', 'charger.restored', 'charger.stale', "
            "'soc.low', 'soc.critical', 'soc.invalid', 'disturbance.injected', "
            "'disturbance.applied', 'disturbance.expired', 'quality.quarantined', "
            "'quality.deduplicated', 'quality.stale', 'plan.proposed', 'plan.approved', "
            "'plan.rejected', 'plan.superseded')",
            name=op.f("ck_sim_event_type"),
        ),
        sa.CheckConstraint(
            "entity_type IN ('run', 'task', 'vehicle', 'charger', 'disturbance', 'record', 'plan')",
            name=op.f("ck_sim_event_entity_type"),
        ),
        sa.CheckConstraint("entity_id <> ''", name=op.f("ck_sim_event_entity_id_not_blank")),
        sa.CheckConstraint(
            "(plan_version IS NULL OR plan_version >= 1)",
            name=op.f("ck_sim_event_plan_version_positive"),
        ),
        sa.CheckConstraint("source <> ''", name=op.f("ck_sim_event_source_not_blank")),
        sa.ForeignKeyConstraint(
            ["command_id"], ["command.command_id"], name=op.f("fk_sim_event_command_id_command")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_sim_event_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_sim_event_run_id_sim_time_min",
        "sim_event",
        ["run_id", "sim_time_min"],
        unique=False,
        postgresql_using="brin",
    )

    # sim_snapshot
    op.create_table(
        "sim_snapshot",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("snapshot_seq", sa.Integer(), nullable=False),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column("state", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "snapshot_seq", name=op.f("pk_sim_snapshot")),
        sa.CheckConstraint("snapshot_seq >= 1", name=op.f("ck_sim_snapshot_snapshot_seq_positive")),
        sa.CheckConstraint("sim_time_min >= 0", name=op.f("ck_sim_snapshot_sim_time_non_negative")),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_sim_snapshot_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # plan
    op.create_table(
        "plan",
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("policy_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("objective_value", sa.Double(), nullable=True),
        sa.Column("kpi_predicted", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("plan_id", name=op.f("pk_plan")),
        sa.UniqueConstraint("run_id", "plan_version", name="uq_plan_run_id_plan_version"),
        sa.CheckConstraint("plan_version >= 1", name=op.f("ck_plan_plan_version_positive")),
        sa.CheckConstraint("base_revision >= 0", name=op.f("ck_plan_base_revision_non_negative")),
        sa.CheckConstraint("policy_id <> ''", name=op.f("ck_plan_policy_not_blank")),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'rejected', 'superseded', 'executing')",
            name=op.f("ck_plan_status"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["sim_run.run_id"], name=op.f("fk_plan_run_id_sim_run"), ondelete="CASCADE"
        ),
    )

    # dispatch_decision
    op.create_table(
        "dispatch_decision",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("decision_seq", sa.Integer(), nullable=False),
        sa.Column("plan_id", sa.Text(), nullable=True),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=True),
        sa.Column("vehicle_id", sa.Text(), nullable=True),
        sa.Column("charger_id", sa.Text(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("candidates", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("objective_value", sa.Double(), nullable=True),
        sa.Column("compute_ms", sa.Double(), nullable=False),
        sa.Column("inputs_hash", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "decision_seq", name=op.f("pk_dispatch_decision")),
        sa.CheckConstraint(
            "decision_seq >= 1",
            name=op.f("ck_dispatch_decision_decision_seq_positive"),
        ),
        sa.CheckConstraint(
            "sim_time_min >= 0",
            name=op.f("ck_dispatch_decision_sim_time_non_negative"),
        ),
        sa.CheckConstraint(
            "trigger <> '' AND action_type <> ''",
            name=op.f("ck_dispatch_decision_cause_not_blank"),
        ),
        sa.CheckConstraint(
            "rationale <> ''",
            name=op.f("ck_dispatch_decision_rationale_not_blank"),
        ),
        sa.CheckConstraint(
            "compute_ms >= 0",
            name=op.f("ck_dispatch_decision_compute_ms_non_negative"),
        ),
        sa.CheckConstraint(
            "inputs_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_dispatch_decision_inputs_hash"),
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["plan.plan_id"], name=op.f("fk_dispatch_decision_plan_id_plan")
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_dispatch_decision_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # observation_receipt
    op.create_table(
        "observation_receipt",
        sa.Column("receipt_id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("before_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("receipt_id", name=op.f("pk_observation_receipt")),
        sa.CheckConstraint(
            "source <> '' AND event_id <> '' AND entity_id <> '' AND field <> ''",
            name=op.f("ck_observation_receipt_identifiers_not_blank"),
        ),
        sa.CheckConstraint(
            "outcome IN ('applied', 'duplicate', 'stale', 'quarantined')",
            name=op.f("ck_observation_receipt_outcome"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_observation_receipt_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # user_action
    op.create_table(
        "user_action",
        sa.Column("action_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("diff", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("action_id", name=op.f("pk_user_action")),
        sa.CheckConstraint(
            "actor <> '' AND target <> ''",
            name=op.f("ck_user_action_identifiers_not_blank"),
        ),
        sa.CheckConstraint(
            "action IN ('approve', 'modify', 'reject')",
            name=op.f("ck_user_action_action"),
        ),
        sa.CheckConstraint(
            "action <> 'reject' OR reason IS NOT NULL",
            name=op.f("ck_user_action_reject_has_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_user_action_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # kpi_result
    op.create_table(
        "kpi_result",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("task_count", sa.Integer(), nullable=False),
        sa.Column("completed_tasks", sa.Integer(), nullable=False),
        sa.Column("completion_rate_pct", sa.Double(), nullable=False),
        sa.Column("on_time_tasks", sa.Integer(), nullable=False),
        sa.Column("on_time_completion_rate_pct", sa.Double(), nullable=False),
        sa.Column("mean_tardiness_min", sa.Double(), nullable=False),
        sa.Column("p90_tardiness_min", sa.Double(), nullable=False),
        sa.Column("charging_sessions", sa.Integer(), nullable=False),
        sa.Column("mean_charge_wait_min_per_session", sa.Double(), nullable=False),
        sa.Column("total_charge_queue_min", sa.Double(), nullable=False),
        sa.Column("total_energy_used_kwh", sa.Double(), nullable=False),
        sa.Column("energy_per_completed_task_kwh", sa.Double(), nullable=False),
        sa.Column("total_charge_delivered_kwh", sa.Double(), nullable=False),
        sa.Column("reserve_violations", sa.Integer(), nullable=False),
        sa.Column("unassigned_tasks", sa.Integer(), nullable=True),
        sa.Column("energy_cost", sa.Double(), nullable=True),
        sa.Column("peak_charge_power_kw", sa.Double(), nullable=True),
        sa.Column("vehicle_utilization_pct", sa.Double(), nullable=True),
        sa.Column("quality_handling_rate_pct", sa.Double(), nullable=True),
        sa.Column("replan_latency_p50_ms", sa.Double(), nullable=True),
        sa.Column("replan_latency_p95_ms", sa.Double(), nullable=True),
        sa.Column("replan_latency_max_ms", sa.Double(), nullable=True),
        sa.PrimaryKeyConstraint("run_id", "scope", name=op.f("pk_kpi_result")),
        sa.CheckConstraint("scope <> ''", name=op.f("ck_kpi_result_scope_not_blank")),
        sa.CheckConstraint(
            "task_count >= 0 AND completed_tasks >= 0 AND on_time_tasks >= 0 AND "
            "charging_sessions >= 0 AND reserve_violations >= 0",
            name=op.f("ck_kpi_result_counts_non_negative"),
        ),
        sa.CheckConstraint(
            "completed_tasks <= task_count AND on_time_tasks <= completed_tasks",
            name=op.f("ck_kpi_result_completed_within_tasks"),
        ),
        sa.CheckConstraint(
            "completion_rate_pct >= 0 AND completion_rate_pct <= 100 AND "
            "on_time_completion_rate_pct >= 0 AND on_time_completion_rate_pct <= 100",
            name=op.f("ck_kpi_result_rates"),
        ),
        sa.CheckConstraint(
            "mean_tardiness_min >= 0 AND p90_tardiness_min >= 0 AND "
            "mean_charge_wait_min_per_session >= 0 AND total_charge_queue_min >= 0 AND "
            "total_energy_used_kwh >= 0 AND energy_per_completed_task_kwh >= 0 AND "
            "total_charge_delivered_kwh >= 0",
            name=op.f("ck_kpi_result_measures_non_negative"),
        ),
        sa.CheckConstraint(
            "(unassigned_tasks IS NULL OR unassigned_tasks >= 0) AND "
            "(energy_cost IS NULL OR energy_cost >= 0) AND "
            "(peak_charge_power_kw IS NULL OR peak_charge_power_kw >= 0) AND "
            "(vehicle_utilization_pct IS NULL OR vehicle_utilization_pct >= 0 AND "
            "vehicle_utilization_pct <= 100) AND "
            "(quality_handling_rate_pct IS NULL OR quality_handling_rate_pct >= 0 AND "
            "quality_handling_rate_pct <= 100) AND "
            "(replan_latency_p50_ms IS NULL OR replan_latency_p50_ms >= 0) AND "
            "(replan_latency_p95_ms IS NULL OR replan_latency_p95_ms >= 0) AND "
            "(replan_latency_max_ms IS NULL OR replan_latency_max_ms >= 0)",
            name=op.f("ck_kpi_result_added_measures"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_kpi_result_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # kpi_task_result
    op.create_table(
        "kpi_task_result",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=True),
        sa.Column("release_min", sa.Double(), nullable=False),
        sa.Column("deadline_min", sa.Double(), nullable=False),
        sa.Column("task_start_min", sa.Double(), nullable=True),
        sa.Column("task_finish_min", sa.Double(), nullable=True),
        sa.Column("tardiness_min", sa.Double(), nullable=True),
        sa.Column("on_time", sa.Boolean(), nullable=False),
        sa.Column("charger_id", sa.Text(), nullable=True),
        sa.Column("charge_wait_min", sa.Double(), nullable=False),
        sa.Column("charge_kwh", sa.Double(), nullable=False),
        sa.Column("soc_before_pct", sa.Double(), nullable=True),
        sa.Column("soc_after_pct", sa.Double(), nullable=True),
        sa.Column("energy_kwh", sa.Double(), nullable=False),
        sa.Column("empty_distance_km", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "task_id", name=op.f("pk_kpi_task_result")),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_after_shift', 'unassigned_no_feasible_vehicle')",
            name=op.f("ck_kpi_task_result_status"),
        ),
        sa.CheckConstraint(
            "release_min >= 0 AND deadline_min > release_min",
            name=op.f("ck_kpi_task_result_window"),
        ),
        sa.CheckConstraint(
            "(task_start_min IS NULL) = (task_finish_min IS NULL) AND "
            "task_start_min >= 0 AND "
            "(task_start_min IS NULL OR task_start_min <= task_finish_min)",
            name=op.f("ck_kpi_task_result_times"),
        ),
        sa.CheckConstraint(
            "(tardiness_min IS NULL OR tardiness_min >= 0)",
            name=op.f("ck_kpi_task_result_tardiness_non_negative"),
        ),
        sa.CheckConstraint(
            "charge_wait_min >= 0 AND charge_kwh >= 0 AND energy_kwh >= 0 AND "
            "empty_distance_km >= 0",
            name=op.f("ck_kpi_task_result_measures_non_negative"),
        ),
        sa.CheckConstraint(
            "(soc_before_pct IS NULL OR soc_before_pct >= 0 AND soc_before_pct <= 100) AND "
            "(soc_after_pct IS NULL OR soc_after_pct >= 0 AND soc_after_pct <= 100)",
            name=op.f("ck_kpi_task_result_soc_range"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_kpi_task_result_run_id_sim_run"),
            ondelete="CASCADE",
        ),
    )

    # evaluation_job
    op.create_table(
        "evaluation_job",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("suite", sa.Text(), nullable=False),
        sa.Column("seeds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_evaluation_job")),
        sa.CheckConstraint("suite <> ''", name=op.f("ck_evaluation_job_suite_not_blank")),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_evaluation_job_status"),
        ),
    )

    # evaluation_trial
    op.create_table(
        "evaluation_trial",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("policy_id", sa.Text(), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("artifacts_path", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint(
            "job_id", "scenario_id", "policy_id", "seed", name=op.f("pk_evaluation_trial")
        ),
        sa.CheckConstraint("policy_id <> ''", name=op.f("ck_evaluation_trial_policy_not_blank")),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["evaluation_job.job_id"],
            name=op.f("fk_evaluation_trial_job_id_evaluation_job"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_evaluation_trial_scenario_id_scenario"),
        ),
    )

    # rl_model
    op.create_table(
        "rl_model",
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("algorithm", sa.Text(), nullable=False),
        sa.Column("train_run_ref", sa.Text(), nullable=True),
        sa.Column("weights_path", sa.Text(), nullable=False),
        sa.Column("weights_hash", sa.Text(), nullable=False),
        sa.Column("obs_schema_version", sa.Text(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint("model_id", name=op.f("pk_rl_model")),
        sa.CheckConstraint(
            "algorithm <> '' AND weights_path <> '' AND obs_schema_version <> ''",
            name=op.f("ck_rl_model_identifiers_not_blank"),
        ),
        sa.CheckConstraint(
            "weights_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_rl_model_weights_hash"),
        ),
    )

    op.create_foreign_key(
        op.f("fk_tariff_period_config_version_id_config_profile"),
        "tariff_period",
        "config_profile",
        ["config_version_id"],
        ["config_version_id"],
    )

    # Two rules of the design are kept by triggers. A trigger refuses like a
    # constraint does, under a name of the same style, so that an error names it.
    op.execute(
        """
        CREATE FUNCTION portev_event_before_insert() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            highest integer;
        BEGIN
            -- Those who write the events of one run take turns: the row of the
            -- run stays locked until the transaction ends, so each event is
            -- checked against every event written before it, in the same
            -- statement or in another.
            SELECT last_event_seq INTO highest
                FROM sim_run WHERE run_id = NEW.run_id FOR UPDATE;
            IF highest IS NOT NULL AND NEW.seq <= highest THEN
                RAISE EXCEPTION 'event % of run % cannot follow event %',
                    NEW.seq, NEW.run_id, highest
                    USING ERRCODE = '23514',
                          CONSTRAINT = 'ck_sim_event_seq_increases',
                          TABLE = 'sim_event',
                          COLUMN = 'seq';
            END IF;
            UPDATE sim_run SET last_event_seq = NEW.seq WHERE run_id = NEW.run_id;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER sim_event_seq_increases BEFORE INSERT ON sim_event"
        " FOR EACH ROW EXECUTE FUNCTION portev_event_before_insert()"
    )
    op.execute(
        """
        CREATE FUNCTION portev_refuse_change() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'a row of % is written once: not changed, not removed',
                TG_TABLE_NAME
                USING ERRCODE = '23514',
                      CONSTRAINT = 'ck_' || TG_TABLE_NAME || '_append_only',
                      TABLE = TG_TABLE_NAME;
        END $$
        """
    )
    for table in ("config_profile", "sim_event"):
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION portev_refuse_change()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_not_truncated BEFORE TRUNCATE ON {table}"
            " FOR EACH STATEMENT EXECUTE FUNCTION portev_refuse_change()"
        )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_tariff_period_config_version_id_config_profile"),
        "tariff_period",
        type_="foreignkey",
    )
    op.drop_table("rl_model")
    op.drop_table("evaluation_trial")
    op.drop_table("evaluation_job")
    op.drop_table("kpi_task_result")
    op.drop_table("kpi_result")
    op.drop_table("user_action")
    op.drop_table("observation_receipt")
    op.drop_table("dispatch_decision")
    op.drop_table("plan")
    op.drop_table("sim_snapshot")
    op.drop_index(
        "ix_sim_event_run_id_sim_time_min", table_name="sim_event", postgresql_using="brin"
    )
    op.drop_table("sim_event")
    op.drop_index(
        "ix_command_outbox_available_at",
        table_name="command_outbox",
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.drop_table("command_outbox")
    op.drop_table("command")
    op.drop_table("charge_session")
    op.drop_table("charge_reservation")
    op.drop_table("task_state")
    op.drop_table("vehicle_soc_log")
    op.drop_table("vehicle_state")
    op.drop_table("sim_run")
    op.drop_table("config_profile")
    # The functions are dropped last: the triggers that use them go with the
    # tables, and a function cannot go while a trigger still uses it.
    op.execute("DROP FUNCTION portev_refuse_change()")
    op.execute("DROP FUNCTION portev_event_before_insert()")
