"""Group A of the database design: the master data a scenario is made of.

Column names are the columns of the dataset CSV files. Measurements are double
precision: the application reads them as Python floats and hands them to the
simulation kernel unchanged. Enumerations are text guarded by a CHECK
constraint, which keeps the values readable in SQL and makes adding one a small
migration.

Deleting a scenario deletes everything that belongs to it. Within a scenario the
structure follows the nodes: delete a node and the edges and travel legs that
use it go with it. Tasks, vehicles, stations and chargers instead refuse the
deletion of a node they still use, because losing one of them silently would
change the scenario.
"""

from sqlalchemy import (
    CheckConstraint,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from portev.persistence.base import Base

LOAD_REGIMES = ("normal", "peak", "stress")
ZONE_TYPES = ("yard", "transfer")
EDGE_DIRECTIONS = ("bidirectional", "oneway")
LOAD_CLASSES = ("standard", "heavy")
PERIOD_TYPES = ("valley", "flat", "peak", "sharp")
SEVERITIES = ("low", "medium", "high")
SOURCE_KINDS = ("dataset", "generated", "manual")
# Each disturbance type comes in exactly one unit, and each data fault is planted
# on exactly one kind of record; the dataset never mixes them.
DISTURBANCE_UNITS = {
    "charger_outage": "charger_count",
    "travel_time_surge": "travel_time_multiplier",
    "urgent_task_surge": "additional_tasks",
    "vehicle_delay": "vehicle_unavailable",
}
FAULT_ENTITY_TYPES = {
    "duplicate_task": "task",
    "missing_soc": "vehicle",
    "soc_outlier": "vehicle",
    "stale_charger_status": "charger",
}


def _choices(pairs: dict[str, str]) -> str:
    """A CHECK expression that allows the given pairs of values and no others."""
    return "(" + ", ".join(f"('{type_}', '{unit}')" for type_, unit in pairs.items()) + ")"


class Scenario(Base):
    __tablename__ = "scenario"

    scenario_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seed: Mapped[int] = mapped_column(Integer)
    load_regime: Mapped[str] = mapped_column(Text)
    shift_length_min: Mapped[float] = mapped_column(Double)
    release_profile: Mapped[str | None] = mapped_column(Text)
    generation_version: Mapped[str] = mapped_column(Text)
    source_kind: Mapped[str] = mapped_column(Text)
    pack_hash: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint("scenario_id <> ''", name="id_not_blank"),
        CheckConstraint("seed >= 0", name="seed_non_negative"),
        CheckConstraint("load_regime IN ('normal', 'peak', 'stress')", name="load_regime"),
        CheckConstraint("shift_length_min > 0", name="shift_length_positive"),
        CheckConstraint("generation_version <> ''", name="generation_version_not_blank"),
        CheckConstraint("source_kind IN ('dataset', 'generated', 'manual')", name="source_kind"),
        CheckConstraint("pack_hash IS NULL OR pack_hash ~ '^[0-9a-f]{64}$'", name="pack_hash"),
    )


class NetworkNode(Base):
    __tablename__ = "network_node"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(Text, primary_key=True)
    grid_row: Mapped[int] = mapped_column(Integer)
    grid_col: Mapped[int] = mapped_column(Integer)
    x_km: Mapped[float] = mapped_column(Double)
    y_km: Mapped[float] = mapped_column(Double)
    zone_type: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("grid_row >= 0 AND grid_col >= 0", name="grid_position"),
        CheckConstraint("x_km >= 0 AND y_km >= 0", name="position"),
        CheckConstraint("zone_type IN ('yard', 'transfer')", name="zone_type"),
    )


class NetworkEdge(Base):
    __tablename__ = "network_edge"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    edge_id: Mapped[str] = mapped_column(Text, primary_key=True)
    from_node: Mapped[str] = mapped_column(Text)
    to_node: Mapped[str] = mapped_column(Text)
    distance_km: Mapped[float] = mapped_column(Double)
    travel_min_empty: Mapped[float] = mapped_column(Double)
    traffic_factor: Mapped[float] = mapped_column(Double)
    direction: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        ForeignKeyConstraint(
            ["scenario_id", "from_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            ondelete="CASCADE",
            name="fk_network_edge_from_node_network_node",
        ),
        ForeignKeyConstraint(
            ["scenario_id", "to_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            ondelete="CASCADE",
            name="fk_network_edge_to_node_network_node",
        ),
        CheckConstraint("distance_km >= 0 AND travel_min_empty >= 0", name="measures_non_negative"),
        CheckConstraint("traffic_factor > 0", name="traffic_factor_positive"),
        CheckConstraint("direction IN ('bidirectional', 'oneway')", name="direction"),
        CheckConstraint("from_node <> to_node", name="endpoints_differ"),
    )


class TravelMatrix(Base):
    __tablename__ = "travel_matrix"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    from_node: Mapped[str] = mapped_column(Text, primary_key=True)
    to_node: Mapped[str] = mapped_column(Text, primary_key=True)
    empty_distance_km: Mapped[float] = mapped_column(Double)
    empty_travel_min: Mapped[float] = mapped_column(Double)
    loaded_distance_km: Mapped[float] = mapped_column(Double)
    loaded_travel_min: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        ForeignKeyConstraint(
            ["scenario_id", "from_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            ondelete="CASCADE",
            name="fk_travel_matrix_from_node_network_node",
        ),
        ForeignKeyConstraint(
            ["scenario_id", "to_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            ondelete="CASCADE",
            name="fk_travel_matrix_to_node_network_node",
        ),
        CheckConstraint(
            "empty_distance_km >= 0 AND empty_travel_min >= 0"
            " AND loaded_distance_km >= 0 AND loaded_travel_min >= 0",
            name="measures_non_negative",
        ),
    )


class Task(Base):
    __tablename__ = "task"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    release_min: Mapped[float] = mapped_column(Double)
    deadline_min: Mapped[float] = mapped_column(Double)
    priority: Mapped[int] = mapped_column(Integer)
    origin_node: Mapped[str] = mapped_column(Text)
    destination_node: Mapped[str] = mapped_column(Text)
    load_class: Mapped[str] = mapped_column(Text)
    loaded_distance_km: Mapped[float] = mapped_column(Double)
    loaded_travel_min: Mapped[float] = mapped_column(Double)
    handling_min: Mapped[float] = mapped_column(Double)
    loaded_kwh_per_km: Mapped[float] = mapped_column(Double)
    handling_energy_kwh: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        ForeignKeyConstraint(
            ["scenario_id", "origin_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_task_origin_node_network_node",
        ),
        ForeignKeyConstraint(
            ["scenario_id", "destination_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_task_destination_node_network_node",
        ),
        CheckConstraint("release_min >= 0 AND deadline_min > release_min", name="time_window"),
        CheckConstraint("priority BETWEEN 1 AND 3", name="priority"),
        CheckConstraint("load_class IN ('standard', 'heavy')", name="load_class"),
        CheckConstraint(
            "loaded_distance_km >= 0 AND loaded_travel_min >= 0 AND handling_min >= 0"
            " AND loaded_kwh_per_km >= 0 AND handling_energy_kwh >= 0",
            name="measures_non_negative",
        ),
        CheckConstraint("origin_node <> destination_node", name="endpoints_differ"),
    )


class Vehicle(Base):
    __tablename__ = "vehicle"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    vehicle_id: Mapped[str] = mapped_column(Text, primary_key=True)
    initial_node: Mapped[str] = mapped_column(Text)
    battery_capacity_kwh: Mapped[float] = mapped_column(Double)
    initial_soc_pct: Mapped[float] = mapped_column(Double)
    reserve_soc_pct: Mapped[float] = mapped_column(Double)
    charge_threshold_pct: Mapped[float] = mapped_column(Double)
    charge_target_pct: Mapped[float] = mapped_column(Double)
    empty_kwh_per_km: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        ForeignKeyConstraint(
            ["scenario_id", "initial_node"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_vehicle_initial_node_network_node",
        ),
        CheckConstraint("battery_capacity_kwh > 0", name="capacity_positive"),
        CheckConstraint(
            "initial_soc_pct BETWEEN 0 AND 100 AND reserve_soc_pct BETWEEN 0 AND 100"
            " AND charge_threshold_pct BETWEEN 0 AND 100 AND charge_target_pct BETWEEN 0 AND 100",
            name="soc_range",
        ),
        CheckConstraint(
            "reserve_soc_pct <= charge_threshold_pct AND charge_threshold_pct <= charge_target_pct",
            name="soc_order",
        ),
        CheckConstraint("empty_kwh_per_km >= 0", name="consumption_non_negative"),
    )


class ChargingStation(Base):
    __tablename__ = "charging_station"

    station_id: Mapped[str] = mapped_column(Text, primary_key=True)
    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE")
    )
    node_id: Mapped[str] = mapped_column(Text)
    max_power_kw: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        # A charger names its station with the scenario as well, so that it can
        # only point at a station of its own scenario.
        UniqueConstraint("scenario_id", "station_id"),
        ForeignKeyConstraint(
            ["scenario_id", "node_id"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_charging_station_node_id_network_node",
        ),
        CheckConstraint("max_power_kw > 0", name="power_positive"),
    )


class Charger(Base):
    __tablename__ = "charger"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    charger_id: Mapped[str] = mapped_column(Text, primary_key=True)
    station_id: Mapped[str] = mapped_column(Text)
    node_id: Mapped[str] = mapped_column(Text)
    power_kw: Mapped[float] = mapped_column(Double)
    available_from_min: Mapped[float] = mapped_column(Double)
    available_to_min: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        ForeignKeyConstraint(
            ["scenario_id", "station_id"],
            ["charging_station.scenario_id", "charging_station.station_id"],
            name="fk_charger_station_id_charging_station",
        ),
        ForeignKeyConstraint(
            ["scenario_id", "node_id"],
            ["network_node.scenario_id", "network_node.node_id"],
            name="fk_charger_node_id_network_node",
        ),
        CheckConstraint("power_kw > 0", name="power_positive"),
        CheckConstraint(
            "available_from_min >= 0 AND available_to_min > available_from_min", name="window"
        ),
    )


class TariffPeriod(Base):
    __tablename__ = "tariff_period"

    # The configuration version the periods belong to; the table of those
    # versions is created by migration 0002, which also adds the key.
    config_version_id: Mapped[str] = mapped_column(
        Text, ForeignKey("config_profile.config_version_id"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    start_min: Mapped[float] = mapped_column(Double)
    end_min: Mapped[float] = mapped_column(Double)
    price_per_kwh: Mapped[float] = mapped_column(Double)
    period_type: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("seq >= 0", name="seq_non_negative"),
        CheckConstraint("start_min >= 0 AND end_min > start_min", name="window"),
        CheckConstraint("price_per_kwh >= 0", name="price_non_negative"),
        CheckConstraint("period_type IN ('valley', 'flat', 'peak', 'sharp')", name="period_type"),
    )


class DisturbanceDef(Base):
    __tablename__ = "disturbance_def"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    event_type: Mapped[str] = mapped_column(Text)
    start_min: Mapped[float] = mapped_column(Double)
    duration_min: Mapped[float] = mapped_column(Double)
    target_id: Mapped[str] = mapped_column(Text)
    magnitude: Mapped[float] = mapped_column(Double)
    unit: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("start_min >= 0 AND duration_min >= 0", name="times_non_negative"),
        CheckConstraint("magnitude > 0", name="magnitude_positive"),
        CheckConstraint(
            "(event_type, unit) IN " + _choices(DISTURBANCE_UNITS), name="event_type_and_unit"
        ),
    )


class DataQualityCase(Base):
    __tablename__ = "data_quality_case"

    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[str] = mapped_column(Text, primary_key=True)
    fault_type: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[str] = mapped_column(Text)
    field_name: Mapped[str | None] = mapped_column(Text)
    injected_value: Mapped[str | None] = mapped_column(Text)
    expected_handling: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "(fault_type, entity_type) IN " + _choices(FAULT_ENTITY_TYPES),
            name="fault_type_and_entity_type",
        ),
        CheckConstraint("severity IN ('low', 'medium', 'high')", name="severity"),
        CheckConstraint("expected_handling <> ''", name="expected_handling_not_blank"),
    )


MASTER_DATA_TABLES = (
    Scenario,
    NetworkNode,
    NetworkEdge,
    TravelMatrix,
    Task,
    Vehicle,
    ChargingStation,
    Charger,
    TariffPeriod,
    DisturbanceDef,
    DataQualityCase,
)
