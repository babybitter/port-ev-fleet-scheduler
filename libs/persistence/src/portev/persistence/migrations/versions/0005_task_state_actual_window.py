"""Allow started tasks in task_state to carry actual_start_min without actual_finish_min

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-14

Mid-run batches write a live task projection while tasks are in status ``started``,
when ``actual_start_min`` is already known and ``actual_finish_min`` is still null.
Migration 0002 applied the symmetric ``window()`` check requiring both timestamps
or neither.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

NEW_ACTUAL_WINDOW = (
    "(actual_start_min IS NULL AND actual_finish_min IS NULL)"
    " OR (actual_start_min IS NOT NULL AND actual_start_min >= 0"
    " AND (actual_finish_min IS NULL OR actual_finish_min >= actual_start_min))"
)
OLD_ACTUAL_WINDOW = (
    "((actual_start_min IS NULL) = (actual_finish_min IS NULL))"
    " AND actual_start_min >= 0"
    " AND (actual_start_min IS NULL OR actual_start_min <= actual_finish_min)"
)


def upgrade() -> None:
    op.drop_constraint(op.f("ck_task_state_actual_window"), "task_state", type_="check")
    op.create_check_constraint(
        op.f("ck_task_state_actual_window"),
        "task_state",
        NEW_ACTUAL_WINDOW,
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_task_state_actual_window"), "task_state", type_="check")
    op.create_check_constraint(
        op.f("ck_task_state_actual_window"),
        "task_state",
        OLD_ACTUAL_WINDOW,
    )
