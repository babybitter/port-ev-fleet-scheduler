"""Immutable charging configuration versions stored in ``config_profile`` and ``tariff_period``.

Migration 0002 already enforces append-only immutability on ``config_profile`` via PostgreSQL
triggers and links ``tariff_period(config_version_id, seq)`` via foreign key. Each saved
charging configuration creates a new immutable ``config_profile`` row (plus its ordered
``tariff_period`` rows when tariff periods are provided) so simulations can reference any
historical ``config_version_id`` directly and reproduce exact charging behavior.
"""

from __future__ import annotations

import csv
import io
import itertools
import math
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Connection, func, insert, select

from portev.persistence.evaluation import ConfigProfile
from portev.persistence.master_data import TariffPeriod

PERIOD_TYPES = ("valley", "flat", "peak", "sharp")
WEIGHT_KEYS = (
    "tardiness",
    "queue_wait",
    "energy",
    "unfinished",
    "reserve_penalty",
    "energy_cost",
    "peak_power",
    "plan_deviation",
)
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CSV_COLUMNS = [
    "charger_id",
    "station_id",
    "node_id",
    "power_kw",
    "available_from_min",
    "available_to_min",
]


class ConfigRefused(ValueError):
    """Raised when a charging configuration payload violates domain or structural rules."""


def _check_id(value: Any, name: str) -> str:
    if not isinstance(value, str) or not ID_PATTERN.match(value):
        raise ConfigRefused(
            f"{name} {value!r} must be 1-64 characters of letters, digits, '_' or '-'."
        )
    return value


def _check_number(value: Any, name: str, *, minimum: float, exclusive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigRefused(f"{name} must be a number, not {type(value).__name__}.")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigRefused(f"{name} must be finite.")
    if exclusive and not number > minimum:
        raise ConfigRefused(f"{name} must be greater than {minimum}.")
    if not exclusive and number < minimum:
        raise ConfigRefused(f"{name} must be at least {minimum}.")
    return number


def validate_stations(raw: Sequence[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], set[str]]:
    """Validate charging stations and return normalized station dicts plus derived station IDs."""
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, row in enumerate(raw, 1):
        station_id = _check_id(row.get("station_id"), f"stations[{index}].station_id")
        if station_id in seen:
            raise ConfigRefused(f"Station {station_id!r} is listed twice.")
        seen.add(station_id)
        specs.append(
            {
                "station_id": station_id,
                "node_id": _check_id(row.get("node_id"), f"stations[{index}].node_id"),
                "max_power_kw": _check_number(
                    row.get("max_power_kw"),
                    f"stations[{index}].max_power_kw",
                    minimum=0,
                    exclusive=True,
                ),
            }
        )
    return specs, seen


def validate_chargers(
    raw: Sequence[Mapping[str, Any]],
    station_by_id: Mapping[str, dict[str, Any]],
    *,
    shift_length_min: float,
    strict_station_match: bool = True,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate chargers and auto-synthesize missing stations when `strict_station_match=False`."""
    if not raw:
        raise ConfigRefused("A configuration version needs at least one charger.")

    stations_map: dict[str, dict[str, Any]] = {k: dict(v) for k, v in station_by_id.items()}
    station_power: dict[str, float] = {}
    specs: list[dict[str, Any]] = []
    seen: set[str] = set()

    for index, row in enumerate(raw, 1):
        charger_id = _check_id(row.get("charger_id"), f"chargers[{index}].charger_id")
        if charger_id in seen:
            raise ConfigRefused(f"Charger {charger_id!r} is listed twice.")
        seen.add(charger_id)

        station_id = _check_id(row.get("station_id"), f"chargers[{index}].station_id")
        node_id = _check_id(row.get("node_id"), f"chargers[{index}].node_id")
        power_kw = _check_number(
            row.get("power_kw"), f"chargers[{index}].power_kw", minimum=0, exclusive=True
        )
        start = _check_number(
            row.get("available_from_min"), f"chargers[{index}].available_from_min", minimum=0
        )
        end = _check_number(
            row.get("available_to_min"), f"chargers[{index}].available_to_min", minimum=0
        )
        if end <= start:
            raise ConfigRefused(f"Charger {charger_id!r} ends ({end}) before it starts ({start}).")
        if start >= shift_length_min:
            raise ConfigRefused(
                f"Charger {charger_id!r} starts at {start}, after shift end {shift_length_min}."
            )

        existing = stations_map.get(station_id)
        if existing is None:
            if strict_station_match:
                raise ConfigRefused(
                    f"Charger {charger_id!r} names station {station_id!r}, which is not listed."
                )
            existing = {
                "station_id": station_id,
                "node_id": node_id,
                "max_power_kw": 0.0,
            }
            stations_map[station_id] = existing
        elif existing["node_id"] != node_id:
            raise ConfigRefused(
                f"Charger {charger_id!r} stands at node {node_id!r}, but station "
                f"{station_id!r} is at {existing['node_id']!r}."
            )

        station_power[station_id] = station_power.get(station_id, 0.0) + power_kw
        specs.append(
            {
                "charger_id": charger_id,
                "station_id": station_id,
                "node_id": node_id,
                "power_kw": power_kw,
                "available_from_min": start,
                "available_to_min": end,
            }
        )

    normalized_stations: list[dict[str, Any]] = []
    for sid in sorted(stations_map):
        st = stations_map[sid]
        total = station_power.get(sid, 0.0)
        if not strict_station_match and st["max_power_kw"] <= 0.0:
            st["max_power_kw"] = total
        if total > float(st["max_power_kw"]) + 1e-9:
            raise ConfigRefused(
                f"Station {sid!r} holds chargers drawing {total:g} kW together, "
                f"more than its {st['max_power_kw']:g} kW limit."
            )
        normalized_stations.append(st)

    return specs, normalized_stations


def validate_tariff(
    raw: Sequence[Mapping[str, Any]], *, shift_length_min: float
) -> list[dict[str, Any]]:
    """Validate ordered non-overlapping TOU tariff periods covering the shift."""
    if not raw:
        return []
    specs: list[dict[str, Any]] = []
    for index, row in enumerate(raw, 1):
        seq_raw = row.get("seq", index - 1)
        if isinstance(seq_raw, bool) or not isinstance(seq_raw, int) or seq_raw < 0:
            raise ConfigRefused(f"tariff[{index}].seq must be a non-negative integer.")
        period_type = row.get("period_type")
        if period_type not in PERIOD_TYPES:
            allowed = ", ".join(PERIOD_TYPES)
            raise ConfigRefused(f"tariff[{index}].period_type {period_type!r} not in {allowed}.")
        start = _check_number(row.get("start_min"), f"tariff[{index}].start_min", minimum=0)
        end = _check_number(row.get("end_min"), f"tariff[{index}].end_min", minimum=0)
        price = _check_number(row.get("price_per_kwh"), f"tariff[{index}].price_per_kwh", minimum=0)
        if end <= start:
            raise ConfigRefused(
                f"tariff period {seq_raw} ends ({end}) before or at start ({start})."
            )
        if start >= shift_length_min or end > shift_length_min + 1e-9:
            raise ConfigRefused(
                f"tariff period {seq_raw} [{start}, {end}] outside [0, {shift_length_min}]."
            )
        specs.append(
            {
                "seq": int(seq_raw),
                "start_min": start,
                "end_min": end,
                "price_per_kwh": price,
                "period_type": str(period_type),
            }
        )

    specs.sort(key=lambda s: (s["start_min"], s["seq"]))
    seqs = [s["seq"] for s in specs]
    if len(set(seqs)) != len(seqs):
        raise ConfigRefused(f"tariff seq repeats: {seqs}.")
    for first, second in itertools.pairwise(specs):
        if second["start_min"] < first["end_min"] - 1e-9:
            raise ConfigRefused(
                f"tariff period {second['seq']} starts at {second['start_min']} before "
                f"period {first['seq']} ends at {first['end_min']}."
            )
    if specs[0]["start_min"] > 1e-9 or specs[-1]["end_min"] < shift_length_min - 1e-9:
        raise ConfigRefused(f"tariff periods must cover the whole shift [0, {shift_length_min}].")
    for idx, item in enumerate(specs):
        item["seq"] = idx
    return specs


def validate_weights(raw: Mapping[str, Any]) -> dict[str, float]:
    """Validate scheduling objective weights (non-negative, at least one strictly positive)."""
    weights: dict[str, float] = {}
    for key in WEIGHT_KEYS:
        weights[key] = _check_number(raw.get(key, 0.0), f"weights.{key}", minimum=0)
    unknown = set(raw) - set(WEIGHT_KEYS)
    if unknown:
        raise ConfigRefused(f"weights has unknown keys: {sorted(unknown)}.")
    if all(w == 0.0 for w in weights.values()):
        raise ConfigRefused("At least one objective weight must be greater than 0.")
    return weights


def validate_version(body: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a complete charging configuration creation request."""
    shift_length_min = _check_number(
        body.get("shift_length_min", 480.0), "shift_length_min", minimum=0, exclusive=True
    )
    raw_stations = body.get("stations") or []
    checked_stations, _ = validate_stations(raw_stations)
    station_by_id = {s["station_id"]: s for s in checked_stations}
    chargers, normalized_stations = validate_chargers(
        body.get("chargers") or [],
        station_by_id,
        shift_length_min=shift_length_min,
        strict_station_match=len(raw_stations) > 0,
    )
    tariff = validate_tariff(body.get("tariff") or [], shift_length_min=shift_length_min)
    weights = validate_weights(body.get("weights") or {})
    notes = body.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise ConfigRefused("notes must be text.")
    return {
        "shift_length_min": shift_length_min,
        "stations": normalized_stations,
        "chargers": chargers,
        "tariff": tariff,
        "weights": weights,
        "notes": notes,
    }


def _serialize_profile(
    row: Mapping[Any, Any], tariff_rows: Sequence[Mapping[Any, Any]]
) -> dict[str, Any]:
    payload: Mapping[str, Any] = row["payload"] or {}
    stored_tariff = payload.get("tariff")
    tariff = (
        list(stored_tariff)
        if isinstance(stored_tariff, list) and stored_tariff
        else [
            {
                "seq": int(t["seq"]),
                "start_min": float(t["start_min"]),
                "end_min": float(t["end_min"]),
                "price_per_kwh": float(t["price_per_kwh"]),
                "period_type": str(t["period_type"]),
            }
            for t in tariff_rows
        ]
    )
    return {
        "config_version_id": str(row["config_version_id"]),
        "kind": str(row["kind"]),
        "version": int(row["version"]),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "shift_length_min": float(payload.get("shift_length_min") or 480.0),
        "stations": list(payload.get("stations") or []),
        "chargers": list(payload.get("chargers") or []),
        "tariff": tariff,
        "weights": dict(payload.get("weights") or {}),
        "notes": payload.get("notes"),
    }


def create_version(
    connection: Connection, body: Mapping[str, Any], *, created_by: str | None
) -> dict[str, Any]:
    """Validate and persist a brand-new immutable charging config profile + tariff rows."""
    checked = validate_version(body)
    so_far = connection.execute(
        select(func.max(ConfigProfile.version)).where(ConfigProfile.kind == "objective_weights")
    ).scalar_one()
    next_version = 1 if so_far is None else int(so_far) + 1
    config_version_id = f"CFG-V{next_version:04d}-{uuid.uuid4().hex[:6].upper()}"

    payload = {
        "shift_length_min": checked["shift_length_min"],
        "stations": checked["stations"],
        "chargers": checked["chargers"],
        "tariff": checked["tariff"],
        "weights": checked["weights"],
        "notes": checked["notes"],
    }
    connection.execute(
        insert(ConfigProfile).values(
            config_version_id=config_version_id,
            kind="objective_weights",
            version=next_version,
            payload=payload,
            schema_version="v1",
            created_by=created_by,
        )
    )
    if checked["tariff"]:
        connection.execute(
            insert(TariffPeriod),
            [
                {
                    "config_version_id": config_version_id,
                    "seq": t["seq"],
                    "start_min": t["start_min"],
                    "end_min": t["end_min"],
                    "price_per_kwh": t["price_per_kwh"],
                    "period_type": t["period_type"],
                }
                for t in checked["tariff"]
            ],
        )
    created = read_version(connection, config_version_id)
    assert created is not None
    return created


def read_version(connection: Connection, config_version_id: str) -> dict[str, Any] | None:
    """Read one immutable configuration profile and its tariff periods."""
    row = (
        connection.execute(
            select(ConfigProfile).where(ConfigProfile.config_version_id == config_version_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    tariff_rows = (
        connection.execute(
            select(TariffPeriod)
            .where(TariffPeriod.config_version_id == config_version_id)
            .order_by(TariffPeriod.seq)
        )
        .mappings()
        .all()
    )
    return _serialize_profile(row, tariff_rows)


def list_versions(connection: Connection, *, limit: int = 50) -> list[dict[str, Any]]:
    """List saved configuration versions newest-first."""
    rows = (
        connection.execute(
            select(ConfigProfile)
            .order_by(ConfigProfile.created_at.desc(), ConfigProfile.version.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    if not rows:
        return []
    ids = [str(r["config_version_id"]) for r in rows]
    all_tariffs = (
        connection.execute(
            select(TariffPeriod)
            .where(TariffPeriod.config_version_id.in_(ids))
            .order_by(TariffPeriod.config_version_id, TariffPeriod.seq)
        )
        .mappings()
        .all()
    )
    by_cfg: dict[str, list[Mapping[Any, Any]]] = {}
    for t in all_tariffs:
        by_cfg.setdefault(str(t["config_version_id"]), []).append(t)
    return [_serialize_profile(r, by_cfg.get(str(r["config_version_id"]), [])) for r in rows]


def parse_charger_csv(text: str) -> list[dict[str, Any]]:
    """Parse chargers CSV text with strict header and numeric parsing."""
    reader = csv.DictReader(io.StringIO(text.strip()))
    if reader.fieldnames is None or [f.strip() for f in reader.fieldnames] != CSV_COLUMNS:
        raise ConfigRefused(f"CSV header must be exactly: {','.join(CSV_COLUMNS)}.")
    rows: list[dict[str, Any]] = []
    for number, row in enumerate(reader, 2):
        cleaned = {k.strip(): (v or "").strip() for k, v in row.items() if k is not None}
        try:
            rows.append(
                {
                    "charger_id": cleaned["charger_id"],
                    "station_id": cleaned["station_id"],
                    "node_id": cleaned["node_id"],
                    "power_kw": float(cleaned["power_kw"]),
                    "available_from_min": float(cleaned["available_from_min"]),
                    "available_to_min": float(cleaned["available_to_min"]),
                }
            )
        except (KeyError, ValueError) as caught:
            raise ConfigRefused(f"CSV line {number}: {caught}") from caught
    if not rows:
        raise ConfigRefused("CSV contains no charger rows.")
    return rows


def chargers_to_csv(chargers: Sequence[Mapping[str, Any]]) -> str:
    """Serialize charger records to standard CSV text."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for charger in chargers:
        writer.writerow({key: charger[key] for key in CSV_COLUMNS})
    return buffer.getvalue()
