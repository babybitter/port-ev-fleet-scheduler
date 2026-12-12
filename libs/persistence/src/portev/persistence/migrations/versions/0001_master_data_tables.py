"""Group A of the database design: the eleven master data tables

Revision ID: 0001
Revises:
Create Date: 2026-12-13 00:25:09.207594

The tables follow the order of the design document, each after the tables it
refers to. `tariff_period` names a configuration version that has no table yet:
the foreign key is added by the migration that creates `config_profile`.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scenario",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("load_regime", sa.Text(), nullable=False),
        sa.Column("shift_length_min", sa.Double(), nullable=False),
        sa.Column("release_profile", sa.Text(), nullable=True),
        sa.Column("generation_version", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("pack_hash", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("scenario_id", name=op.f("pk_scenario")),
        sa.CheckConstraint("scenario_id <> ''", name=op.f("ck_scenario_id_not_blank")),
        sa.CheckConstraint("seed >= 0", name=op.f("ck_scenario_seed_non_negative")),
        sa.CheckConstraint(
            "load_regime IN ('normal', 'peak', 'stress')", name=op.f("ck_scenario_load_regime")
        ),
        sa.CheckConstraint("shift_length_min > 0", name=op.f("ck_scenario_shift_length_positive")),
        sa.CheckConstraint(
            "generation_version <> ''", name=op.f("ck_scenario_generation_version_not_blank")
        ),
        sa.CheckConstraint(
            "source_kind IN ('dataset', 'generated', 'manual')",
            name=op.f("ck_scenario_source_kind"),
        ),
        sa.CheckConstraint(
            "pack_hash IS NULL OR pack_hash ~ '^[0-9a-f]{64}$'", name=op.f("ck_scenario_pack_hash")
        ),
    )
    op.create_table(
        "network_node",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("grid_row", sa.Integer(), nullable=False),
        sa.Column("grid_col", sa.Integer(), nullable=False),
        sa.Column("x_km", sa.Double(), nullable=False),
        sa.Column("y_km", sa.Double(), nullable=False),
        sa.Column("zone_type", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "node_id", name=op.f("pk_network_node")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_network_node_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "grid_row >= 0 AND grid_col >= 0", name=op.f("ck_network_node_grid_position")
        ),
        sa.CheckConstraint("x_km >= 0 AND y_km >= 0", name=op.f("ck_network_node_position")),
        sa.CheckConstraint(
            "zone_type IN ('yard', 'transfer')", name=op.f("ck_network_node_zone_type")
        ),
    )
    op.create_table(
        "network_edge",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("edge_id", sa.Text(), nullable=False),
        sa.Column("from_node", sa.Text(), nullable=False),
        sa.Column("to_node", sa.Text(), nullable=False),
        sa.Column("distance_km", sa.Double(), nullable=False),
        sa.Column("travel_min_empty", sa.Double(), nullable=False),
        sa.Column("traffic_factor", sa.Double(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "edge_id", name=op.f("pk_network_edge")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_network_edge_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "from_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_network_edge_from_node_network_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "to_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_network_edge_to_node_network_node",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("from_node <> to_node", name=op.f("ck_network_edge_endpoints_differ")),
        sa.CheckConstraint(
            "distance_km >= 0 AND travel_min_empty >= 0",
            name=op.f("ck_network_edge_measures_non_negative"),
        ),
        sa.CheckConstraint(
            "traffic_factor > 0", name=op.f("ck_network_edge_traffic_factor_positive")
        ),
        sa.CheckConstraint(
            "direction IN ('bidirectional', 'oneway')", name=op.f("ck_network_edge_direction")
        ),
    )
    op.create_table(
        "travel_matrix",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("from_node", sa.Text(), nullable=False),
        sa.Column("to_node", sa.Text(), nullable=False),
        sa.Column("empty_distance_km", sa.Double(), nullable=False),
        sa.Column("empty_travel_min", sa.Double(), nullable=False),
        sa.Column("loaded_distance_km", sa.Double(), nullable=False),
        sa.Column("loaded_travel_min", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint(
            "scenario_id", "from_node", "to_node", name=op.f("pk_travel_matrix")
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_travel_matrix_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "from_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_travel_matrix_from_node_network_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "to_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_travel_matrix_to_node_network_node",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "empty_distance_km >= 0 AND empty_travel_min >= 0"
            " AND loaded_distance_km >= 0 AND loaded_travel_min >= 0",
            name=op.f("ck_travel_matrix_measures_non_negative"),
        ),
    )
    op.create_table(
        "task",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("release_min", sa.Double(), nullable=False),
        sa.Column("deadline_min", sa.Double(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("origin_node", sa.Text(), nullable=False),
        sa.Column("destination_node", sa.Text(), nullable=False),
        sa.Column("load_class", sa.Text(), nullable=False),
        sa.Column("loaded_distance_km", sa.Double(), nullable=False),
        sa.Column("loaded_travel_min", sa.Double(), nullable=False),
        sa.Column("handling_min", sa.Double(), nullable=False),
        sa.Column("loaded_kwh_per_km", sa.Double(), nullable=False),
        sa.Column("handling_energy_kwh", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "task_id", name=op.f("pk_task")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_task_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "origin_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_task_origin_node_network_node",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "destination_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_task_destination_node_network_node",
        ),
        sa.CheckConstraint(
            "release_min >= 0 AND deadline_min > release_min", name=op.f("ck_task_time_window")
        ),
        sa.CheckConstraint("priority BETWEEN 1 AND 3", name=op.f("ck_task_priority")),
        sa.CheckConstraint("load_class IN ('standard', 'heavy')", name=op.f("ck_task_load_class")),
        sa.CheckConstraint(
            "loaded_distance_km >= 0 AND loaded_travel_min >= 0 AND handling_min >= 0"
            " AND loaded_kwh_per_km >= 0 AND handling_energy_kwh >= 0",
            name=op.f("ck_task_measures_non_negative"),
        ),
        sa.CheckConstraint(
            "origin_node <> destination_node", name=op.f("ck_task_endpoints_differ")
        ),
    )
    op.create_table(
        "vehicle",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("vehicle_id", sa.Text(), nullable=False),
        sa.Column("initial_node", sa.Text(), nullable=False),
        sa.Column("battery_capacity_kwh", sa.Double(), nullable=False),
        sa.Column("initial_soc_pct", sa.Double(), nullable=False),
        sa.Column("reserve_soc_pct", sa.Double(), nullable=False),
        sa.Column("charge_threshold_pct", sa.Double(), nullable=False),
        sa.Column("charge_target_pct", sa.Double(), nullable=False),
        sa.Column("empty_kwh_per_km", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "vehicle_id", name=op.f("pk_vehicle")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_vehicle_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "initial_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_vehicle_initial_node_network_node",
        ),
        sa.CheckConstraint("battery_capacity_kwh > 0", name=op.f("ck_vehicle_capacity_positive")),
        sa.CheckConstraint(
            "initial_soc_pct BETWEEN 0 AND 100 AND reserve_soc_pct BETWEEN 0 AND 100"
            " AND charge_threshold_pct BETWEEN 0 AND 100 AND charge_target_pct BETWEEN 0 AND 100",
            name=op.f("ck_vehicle_soc_range"),
        ),
        sa.CheckConstraint(
            "reserve_soc_pct <= charge_threshold_pct AND charge_threshold_pct <= charge_target_pct",
            name=op.f("ck_vehicle_soc_order"),
        ),
        sa.CheckConstraint(
            "empty_kwh_per_km >= 0", name=op.f("ck_vehicle_consumption_non_negative")
        ),
    )
    op.create_table(
        "charging_station",
        sa.Column("station_id", sa.Text(), nullable=False),
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("max_power_kw", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("station_id", name=op.f("pk_charging_station")),
        # A charger names its station together with the scenario, so that it can
        # only point at a station of its own scenario.
        sa.UniqueConstraint(
            "scenario_id", "station_id", name=op.f("uq_charging_station_scenario_id")
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_charging_station_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "node_id"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_charging_station_node_id_network_node",
        ),
        sa.CheckConstraint("max_power_kw > 0", name=op.f("ck_charging_station_power_positive")),
    )
    op.create_table(
        "charger",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("charger_id", sa.Text(), nullable=False),
        sa.Column("station_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("power_kw", sa.Double(), nullable=False),
        sa.Column("available_from_min", sa.Double(), nullable=False),
        sa.Column("available_to_min", sa.Double(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "charger_id", name=op.f("pk_charger")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_charger_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "station_id"],
            ["charging_station.scenario_id", "charging_station.station_id"],
            name="fk_charger_station_id_charging_station",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id", "node_id"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_charger_node_id_network_node",
        ),
        sa.CheckConstraint("power_kw > 0", name=op.f("ck_charger_power_positive")),
        sa.CheckConstraint(
            "available_from_min >= 0 AND available_to_min > available_from_min",
            name=op.f("ck_charger_window"),
        ),
    )
    op.create_table(
        "tariff_period",
        sa.Column("config_version_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("start_min", sa.Double(), nullable=False),
        sa.Column("end_min", sa.Double(), nullable=False),
        sa.Column("price_per_kwh", sa.Double(), nullable=False),
        sa.Column("period_type", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("config_version_id", "seq", name=op.f("pk_tariff_period")),
        sa.CheckConstraint("seq >= 0", name=op.f("ck_tariff_period_seq_non_negative")),
        sa.CheckConstraint(
            "start_min >= 0 AND end_min > start_min", name=op.f("ck_tariff_period_window")
        ),
        sa.CheckConstraint("price_per_kwh >= 0", name=op.f("ck_tariff_period_price_non_negative")),
        sa.CheckConstraint(
            "period_type IN ('valley', 'flat', 'peak', 'sharp')",
            name=op.f("ck_tariff_period_period_type"),
        ),
    )
    op.create_table(
        "disturbance_def",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("start_min", sa.Double(), nullable=False),
        sa.Column("duration_min", sa.Double(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("magnitude", sa.Double(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "event_id", name=op.f("pk_disturbance_def")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_disturbance_def_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "start_min >= 0 AND duration_min >= 0",
            name=op.f("ck_disturbance_def_times_non_negative"),
        ),
        sa.CheckConstraint("magnitude > 0", name=op.f("ck_disturbance_def_magnitude_positive")),
        # Each disturbance type comes in exactly one unit.
        sa.CheckConstraint(
            "(event_type, unit) IN (('charger_outage', 'charger_count'),"
            " ('travel_time_surge', 'travel_time_multiplier'),"
            " ('urgent_task_surge', 'additional_tasks'),"
            " ('vehicle_delay', 'vehicle_unavailable'))",
            name=op.f("ck_disturbance_def_event_type_and_unit"),
        ),
    )
    op.create_table(
        "data_quality_case",
        sa.Column("scenario_id", sa.Text(), nullable=False),
        sa.Column("case_id", sa.Text(), nullable=False),
        sa.Column("fault_type", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("field_name", sa.Text(), nullable=True),
        sa.Column("injected_value", sa.Text(), nullable=True),
        sa.Column("expected_handling", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("scenario_id", "case_id", name=op.f("pk_data_quality_case")),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["scenario.scenario_id"],
            name=op.f("fk_data_quality_case_scenario_id_scenario"),
            ondelete="CASCADE",
        ),
        # Each data fault is planted on exactly one kind of record.
        sa.CheckConstraint(
            "(fault_type, entity_type) IN (('duplicate_task', 'task'),"
            " ('missing_soc', 'vehicle'), ('soc_outlier', 'vehicle'),"
            " ('stale_charger_status', 'charger'))",
            name=op.f("ck_data_quality_case_fault_type_and_entity_type"),
        ),
        sa.CheckConstraint(
            "severity IN ('low', 'medium', 'high')", name=op.f("ck_data_quality_case_severity")
        ),
        sa.CheckConstraint(
            "expected_handling <> ''",
            name=op.f("ck_data_quality_case_expected_handling_not_blank"),
        ),
    )


def downgrade() -> None:
    op.drop_table("data_quality_case")
    op.drop_table("disturbance_def")
    op.drop_table("tariff_period")
    op.drop_table("charger")
    op.drop_table("charging_station")
    op.drop_table("vehicle")
    op.drop_table("task")
    op.drop_table("travel_matrix")
    op.drop_table("network_edge")
    op.drop_table("network_node")
    op.drop_table("scenario")
