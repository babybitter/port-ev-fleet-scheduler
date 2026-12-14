"""A scenario of the master data, assembled as the scenario contract writes it.

The API reads the master data and gives a run its scenario (the first of the
five data flows of the database design): the rows of the tables under the names
of the fields of the contract, the tariff of a configuration version when the
run names one, and the disturbances and the quality cases the scenario has
scheduled. The model of the contract does the typing and the checking: what it
refuses is not a scenario a run can be started on.

Nothing is looked up in a table of correspondences: the columns were made to be
the fields of the contract, and the import keeps them so.
"""

from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, select

from portev.contracts import ConfigVersion, Scenario, parse_config_version
from portev.persistence import master_data as tables
from portev.persistence.evaluation import ConfigProfile


class NotAScenario(ValueError):
    """What the master data holds under an identifier is not a scenario a run can be started on."""


def scenario_of(
    connection: Connection, scenario_id: str, *, config_version_id: str | None = None
) -> dict[str, Any] | None:
    """The scenario `scenario_id` as the scenario contract writes it; None when there is none.

    Its tariff is that of `config_version_id`, when the run names one and the
    version has periods; a scenario has no tariff of its own.
    """
    header = (
        connection.execute(
            select(tables.Scenario).where(tables.Scenario.scenario_id == scenario_id)
        )
        .mappings()
        .first()
    )
    if header is None:
        return None
    stations = {
        row["station_id"]: dict(row)
        for row in connection.execute(
            select(tables.ChargingStation).where(tables.ChargingStation.scenario_id == scenario_id)
        ).mappings()
    }

    def rows(model: Any, *order: Any) -> list[dict[str, Any]]:
        found = connection.execute(
            select(model).where(model.scenario_id == scenario_id).order_by(*order)
        ).mappings()
        return [dict(row) for row in found]

    tariff: list[dict[str, Any]] = []
    if config_version_id is not None:
        tariff = [
            dict(row)
            for row in connection.execute(
                select(tables.TariffPeriod)
                .where(tables.TariffPeriod.config_version_id == config_version_id)
                .order_by(tables.TariffPeriod.seq)
            ).mappings()
        ]
    raw: dict[str, Any] = {
        key: header[key]
        for key in (
            "seed",
            "load_regime",
            "shift_length_min",
            "release_profile",
            "generation_version",
        )
    } | {
        "scenario_id": scenario_id,
        "nodes": _without(rows(tables.NetworkNode, tables.NetworkNode.node_id)),
        "edges": _without(rows(tables.NetworkEdge, tables.NetworkEdge.edge_id)),
        "travel_matrix": _without(
            rows(tables.TravelMatrix, tables.TravelMatrix.from_node, tables.TravelMatrix.to_node)
        ),
        "tasks": _without(rows(tables.Task, tables.Task.task_id)),
        "vehicles": _without(rows(tables.Vehicle, tables.Vehicle.vehicle_id)),
        "stations": _without([stations[key] for key in sorted(stations)]),
        "chargers": _without(rows(tables.Charger, tables.Charger.charger_id)),
        "tariff": [
            {key: row[key] for key in ("start_min", "end_min", "price_per_kwh", "period_type")}
            for row in tariff
        ],
        "disturbances": _without(rows(tables.DisturbanceDef, tables.DisturbanceDef.event_id)),
        "quality_cases": _without(rows(tables.DataQualityCase, tables.DataQualityCase.case_id)),
    }
    try:
        return Scenario.model_validate(raw).model_dump()
    except ValidationError as caught:
        raise NotAScenario(
            f"scenario {scenario_id} as the master data holds it: {caught}"
        ) from caught


def config_of(connection: Connection, config_version_id: str) -> dict[str, Any] | None:
    """The configuration version `config_version_id` as the config contract writes it.

    None when there is no such version. The table keeps the version columns and
    the payload apart; the contract puts them in one object, told apart by `kind`.
    """
    found = (
        connection.execute(
            select(ConfigProfile).where(ConfigProfile.config_version_id == config_version_id)
        )
        .mappings()
        .first()
    )
    if found is None:
        return None
    raw = {
        "config_version_id": found["config_version_id"],
        "kind": found["kind"],
        "version": found["version"],
        "created_by": found["created_by"],
        "payload": dict(found["payload"]),
    }
    try:
        told: ConfigVersion = parse_config_version(raw)
    except ValidationError as caught:
        raise NotAScenario(
            f"configuration version {config_version_id} as it is kept: {caught}"
        ) from caught
    return told.model_dump()


def _without(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows as the contract writes them: the scenario is said once, at the top."""
    return [{key: value for key, value in row.items() if key != "scenario_id"} for row in rows]
