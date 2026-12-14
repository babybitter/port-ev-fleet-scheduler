"""The jobs of the simulation workers, and the last event a snapshot includes

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14

A request that needs the simulation is queued as a row of `sim_job` and
answered with 202 (docs/adr/0023). The row follows the job to one of its ends,
so that what came of a request can be read after the API was restarted, and a
job that failed for a reason of the worker can be taken up again.

`sim_snapshot` says which event its state includes last: a client that replays
a run takes a snapshot and applies to it the events numbered after it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sim_job",
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("op", sa.Text(), nullable=False),
        sa.Column("args", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("command_id", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("batches", sa.Integer(), nullable=False),
        sa.Column("sim_time_min", sa.Double(), nullable=False),
        sa.Column("failure", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_sim_job")),
        sa.CheckConstraint(
            "op IN ('run.start', 'run.advance', 'run.inject', 'run.cancel', 'run.snapshot')",
            name=op.f("ck_sim_job_op"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_sim_job_status"),
        ),
        sa.CheckConstraint(
            "failure IS NULL OR failure IN"
            " ('refused', 'worker_died', 'timeout', 'abandoned', 'not_kept')",
            name=op.f("ck_sim_job_failure"),
        ),
        sa.CheckConstraint("attempts >= 0 AND batches >= 0", name=op.f("ck_sim_job_counts")),
        sa.CheckConstraint("sim_time_min >= 0", name=op.f("ck_sim_job_sim_time")),
        sa.CheckConstraint(
            "(status IN ('completed', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name=op.f("ck_sim_job_ended"),
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (failure IS NOT NULL) AND (failure IS NULL) = (error IS NULL)",
            name=op.f("ck_sim_job_failure_says_why"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["sim_run.run_id"],
            name=op.f("fk_sim_job_run_id_sim_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["command_id"],
            ["command.command_id"],
            name=op.f("fk_sim_job_command_id_command"),
        ),
    )
    # The scheduler asks for the queued jobs, the oldest first.
    op.create_index(
        "ix_sim_job_status_created_at",
        "sim_job",
        ["status", "created_at"],
        postgresql_where=sa.text("status = 'queued'"),
    )

    # A snapshot written before this migration said nothing of what it includes;
    # none was ever written by this system, and one that was held nothing later
    # than its first event.
    op.add_column("sim_snapshot", sa.Column("last_event_seq", sa.Integer(), nullable=True))
    op.execute("UPDATE sim_snapshot SET last_event_seq = 0")
    op.alter_column("sim_snapshot", "last_event_seq", nullable=False)
    op.create_check_constraint(
        op.f("ck_sim_snapshot_last_event_seq_non_negative"),
        "sim_snapshot",
        "last_event_seq >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_sim_snapshot_last_event_seq_non_negative"), "sim_snapshot", type_="check"
    )
    op.drop_column("sim_snapshot", "last_event_seq")
    op.drop_index("ix_sim_job_status_created_at", table_name="sim_job")
    op.drop_table("sim_job")
