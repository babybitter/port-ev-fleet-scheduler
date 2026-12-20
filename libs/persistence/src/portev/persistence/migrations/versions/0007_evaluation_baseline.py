"""Keep the chosen baseline when rebuilding a report after a restart."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evaluation_job", sa.Column("baseline", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("evaluation_job", "baseline")
