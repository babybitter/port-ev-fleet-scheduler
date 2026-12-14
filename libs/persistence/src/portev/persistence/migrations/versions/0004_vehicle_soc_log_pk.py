"""Include seq in the primary key of vehicle_soc_log

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-14

The database design specifies (run_id, vehicle_id, seq) as the composite primary
key of `vehicle_soc_log` so a vehicle records one row per SOC-changing event
over a shift. Migration 0002 omitted `seq` from the primary key.
"""

from alembic import op

# revision identifiers, used by Alembic.
revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(op.f("pk_vehicle_soc_log"), "vehicle_soc_log", type_="primary")
    op.create_primary_key(
        op.f("pk_vehicle_soc_log"), "vehicle_soc_log", ["run_id", "vehicle_id", "seq"]
    )


def downgrade() -> None:
    op.drop_constraint(op.f("pk_vehicle_soc_log"), "vehicle_soc_log", type_="primary")
    op.create_primary_key(op.f("pk_vehicle_soc_log"), "vehicle_soc_log", ["run_id", "vehicle_id"])
