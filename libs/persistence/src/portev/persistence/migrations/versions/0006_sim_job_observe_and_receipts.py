"""Allow run.observe in sim_job and index observation_receipt lookups

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-14

``run.observe`` delivers telemetry updates and data-quality cases into a run
via the worker protocol and persists outcomes into ``observation_receipt``.
An index on ``(run_id, source, event_id)`` keeps source-level deduplication
and audit reads fast.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

NEW_JOB_OPS = (
    "op IN ('run.start', 'run.advance', 'run.inject', 'run.observe', 'run.cancel', 'run.snapshot')"
)
OLD_JOB_OPS = "op IN ('run.start', 'run.advance', 'run.inject', 'run.cancel', 'run.snapshot')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_sim_job_op"), "sim_job", type_="check")
    op.create_check_constraint(op.f("ck_sim_job_op"), "sim_job", NEW_JOB_OPS)
    op.create_index(
        "ix_observation_receipt_run_source_event",
        "observation_receipt",
        ["run_id", "source", "event_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_observation_receipt_run_source_event", table_name="observation_receipt")
    op.drop_constraint(op.f("ck_sim_job_op"), "sim_job", type_="check")
    op.create_check_constraint(op.f("ck_sim_job_op"), "sim_job", OLD_JOB_OPS)
