"""Assemble contract-validated scenario payloads directly from a read DataPack."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from portev.contracts import Scenario as ScenarioContract
from portev.persistence.pack import DataPack, station_rows


def _clean_rows(rows: Sequence[dict[str, Any] | None]) -> list[dict[str, Any]]:
    return [row for row in rows if row is not None]


def _by_scenario(
    rows: Sequence[dict[str, Any] | None], *, drop_id: bool = True
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row is None:
            continue
        sid = str(row["scenario_id"])
        clean = {k: v for k, v in row.items() if not (drop_id and k == "scenario_id")}
        grouped[sid].append(clean)
    return grouped


def contracts_from_pack(pack: DataPack) -> dict[str, dict[str, Any]]:
    """Build ``{scenario_id: scenario_contract_dict}`` without hitting the database."""
    nodes = _by_scenario(pack.files["nodes.csv"].rows)
    edges = _by_scenario(pack.files["network_edges.csv"].rows)
    legs = _by_scenario(pack.files["travel_matrix.csv"].rows)
    tasks = _by_scenario(pack.files["tasks.csv"].rows)
    vehicles = _by_scenario(pack.files["vehicles.csv"].rows)
    disturbances = _by_scenario(pack.files["scenario_events.csv"].rows)
    quality_cases = _by_scenario(pack.files["data_quality_cases.csv"].rows)

    station_map = station_rows(pack)
    stations = _by_scenario(list(station_map.values()))
    chargers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in _clean_rows(pack.files["chargers.csv"].rows):
        sid = str(row["scenario_id"])
        clean = {k: v for k, v in row.items() if k != "scenario_id"}
        clean["station_id"] = station_map[(sid, str(row["node_id"]))]["station_id"]
        chargers[sid].append(clean)

    out: dict[str, dict[str, Any]] = {}
    for header in _clean_rows(pack.files["scenarios.csv"].rows):
        sid = str(header["scenario_id"])
        raw = {
            "scenario_id": sid,
            "seed": header["seed"],
            "load_regime": header["load_regime"],
            "shift_length_min": header["shift_length_min"],
            "release_profile": header["release_profile"],
            "generation_version": header["generation_version"],
            "nodes": nodes.get(sid, []),
            "edges": edges.get(sid, []),
            "travel_matrix": legs.get(sid, []),
            "tasks": tasks.get(sid, []),
            "vehicles": vehicles.get(sid, []),
            "stations": stations.get(sid, []),
            "chargers": chargers.get(sid, []),
            "tariff": [],
            "disturbances": disturbances.get(sid, []),
            "quality_cases": quality_cases.get(sid, []),
        }
        out[sid] = ScenarioContract.model_validate(raw).model_dump()
    return out
