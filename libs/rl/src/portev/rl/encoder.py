"""Padded variable-size observation encoder for Port EV fleet RL models.

Converts an ``Observation`` from ``portev.sim`` into a fixed-shape float32
tensor supporting up to ``MAX_VEHICLES`` vehicles, ``MAX_TASKS`` waiting tasks,
``MAX_CHARGERS`` chargers, and ``MAX_NODES`` port graph nodes. Entities are
sorted deterministically by ID so identical observations always encode to
identical vectors across runs and platforms.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from portev.sim import (
    Assignment,
    ChargerStatus,
    Observation,
    QualityStatus,
    TaskView,
    VehicleView,
)

OBS_SCHEMA_VERSION = "portev.obs.v1"
MAX_VEHICLES = 16
MAX_TASKS = 48
MAX_CHARGERS = 8
MAX_NODES = 24

VEHICLE_FEATS = 10
TASK_FEATS = 10
CHARGER_FEATS = 8
GLOBAL_FEATS = 6
NODE_FEATS = 4
CANDIDATE_FEATS = 12

OBS_DIM = (
    MAX_VEHICLES * VEHICLE_FEATS
    + MAX_TASKS * TASK_FEATS
    + MAX_CHARGERS * CHARGER_FEATS
    + GLOBAL_FEATS
    + MAX_NODES * NODE_FEATS
)

_ACTIVITY_CODES: dict[str, float] = {
    "idle": 0.0,
    "moving_empty": 0.25,
    "moving_loaded": 0.5,
    "handling": 0.75,
    "queued": 0.35,
    "charging": 0.6,
    "unavailable": 0.9,
    "quarantined": 1.0,
}


@dataclass(frozen=True, slots=True)
class EntityMaps:
    """Index lookups tying padded tensor rows back to domain entity IDs."""

    vehicle_ids: tuple[str, ...]
    task_ids: tuple[str, ...]
    charger_ids: tuple[str, ...]


def _tariff_price(obs: Observation, minute: float) -> float:
    if not obs.tariff:
        return 0.5
    for period in obs.tariff:
        if period.window.start_min <= minute < period.window.end_min:
            return float(period.price_per_kwh)
    return float(obs.tariff[-1].price_per_kwh)


def encode_observation(
    obs: Observation,
    *,
    waiting_tasks: Sequence[TaskView] | None = None,
    node_count: int = 12,
) -> tuple[NDArray[np.float32], EntityMaps]:
    """Encode ``obs`` into a fixed-length ``OBS_DIM`` float32 feature vector."""
    vec = np.zeros(OBS_DIM, dtype=np.float32)
    now = float(obs.now)
    shift_end = max(1.0, float(obs.shift.end_min))
    time_rem = max(0.0, shift_end - now)

    vehicles = sorted(obs.vehicles.values(), key=lambda v: v.vehicle_id)[:MAX_VEHICLES]
    if waiting_tasks is None:
        tasks = sorted(
            (tv for tv in obs.tasks.values() if str(tv.status.value) == "released"),
            key=lambda tv: (float(tv.task.deadline_min), int(tv.task.priority), tv.task_id),
        )[:MAX_TASKS]
    else:
        tasks = list(waiting_tasks)[:MAX_TASKS]
    chargers = sorted(obs.chargers.values(), key=lambda c: c.charger_id)[:MAX_CHARGERS]

    offset = 0
    for idx in range(MAX_VEHICLES):
        base = offset + idx * VEHICLE_FEATS
        if idx < len(vehicles):
            vv = vehicles[idx]
            vf = vv.when_free
            v = vf.vehicle
            free_in = max(0.0, float(vf.available_from_min) - now)
            vec[base + 0] = 1.0
            vec[base + 1] = float(vf.soc_pct) / 100.0
            vec[base + 2] = float(v.reserve_soc_pct) / 100.0
            vec[base + 3] = float(v.charge_threshold_pct) / 100.0
            vec[base + 4] = 1.0 if float(vf.soc_pct) <= float(v.charge_threshold_pct) else 0.0
            vec[base + 5] = min(free_in / 120.0, 2.0)
            vec[base + 6] = _ACTIVITY_CODES.get(str(vv.activity.value), 0.0)
            vec[base + 7] = 1.0 if vv.quality == QualityStatus.VALID else 0.0
            vec[base + 8] = 1.0 if vv.task_id is None else 0.0
            vec[base + 9] = min(float(v.battery_capacity_kwh) / 300.0, 2.0)
    offset += MAX_VEHICLES * VEHICLE_FEATS

    for idx in range(MAX_TASKS):
        base = offset + idx * TASK_FEATS
        if idx < len(tasks):
            tv = tasks[idx]
            t = tv.task
            slack = float(t.deadline_min) - now
            vec[base + 0] = 1.0
            vec[base + 1] = (4.0 - float(t.priority)) / 3.0
            vec[base + 2] = float(np.clip(slack / 120.0, -2.0, 2.0))
            vec[base + 3] = 1.0 if slack < 30.0 else 0.0
            vec[base + 4] = 1.0 if slack < 0.0 else 0.0
            vec[base + 5] = min(float(t.loaded_distance_km) / 10.0, 2.0)
            vec[base + 6] = min(float(t.loaded_travel_min) / 60.0, 2.0)
            vec[base + 7] = min(
                (float(t.loaded_distance_km) * float(t.loaded_kwh_per_km)) / 40.0,
                2.0,
            )
            vec[base + 8] = max(0.0, float(t.release_min) - now) / 60.0
            vec[base + 9] = 1.0 if tv.planned_finish_min is None else 0.0
    offset += MAX_TASKS * TASK_FEATS

    for idx in range(MAX_CHARGERS):
        base = offset + idx * CHARGER_FEATS
        if idx < len(chargers):
            cv = chargers[idx]
            ch = cv.charger
            busy_in = max(0.0, float(cv.busy_until_min) - now)
            vec[base + 0] = 1.0
            vec[base + 1] = 1.0 if cv.status == ChargerStatus.AVAILABLE else 0.0
            vec[base + 2] = 1.0 if cv.status == ChargerStatus.OCCUPIED else 0.0
            vec[base + 3] = (
                1.0 if cv.status in {ChargerStatus.OUT_OF_SERVICE, ChargerStatus.STALE} else 0.0
            )
            vec[base + 4] = min(float(ch.power_kw) / 120.0, 2.0)
            vec[base + 5] = min(busy_in / 120.0, 2.0)
            vec[base + 6] = min(len(cv.reservations) / 4.0, 2.0)
            vec[base + 7] = min(len(cv.outages) / 2.0, 2.0)
    offset += MAX_CHARGERS * CHARGER_FEATS

    valid_vehicles = sum(1 for v in vehicles if v.quality == QualityStatus.VALID)
    avail_chargers = sum(
        1 for c in chargers if c.status in {ChargerStatus.AVAILABLE, ChargerStatus.OCCUPIED}
    )
    low_soc = sum(
        1
        for v in vehicles
        if v.quality == QualityStatus.VALID
        and float(v.when_free.soc_pct) <= float(v.when_free.vehicle.charge_threshold_pct)
    )
    urgent = sum(1 for tv in tasks if float(tv.task.deadline_min) - now < 30.0)
    vec[offset + 0] = now / shift_end
    vec[offset + 1] = time_rem / shift_end
    vec[offset + 2] = min(len(tasks) / max(1.0, float(MAX_TASKS)), 1.0)
    vec[offset + 3] = valid_vehicles / max(1.0, float(len(vehicles)))
    vec[offset + 4] = avail_chargers / max(1.0, float(len(chargers)))
    vec[offset + 5] = (low_soc + urgent) / max(1.0, float(len(vehicles) + len(tasks)))
    offset += GLOBAL_FEATS

    n_nodes = min(MAX_NODES, max(1, node_count))
    vec[offset : offset + n_nodes * NODE_FEATS] = 1.0
    return vec, EntityMaps(
        vehicle_ids=tuple(v.vehicle_id for v in vehicles),
        task_ids=tuple(tv.task_id for tv in tasks),
        charger_ids=tuple(c.charger_id for c in chargers),
    )


def encode_candidate_features(
    obs: Observation,
    vehicle_view: VehicleView,
    task_view: TaskView,
    assignment: Assignment,
    charger_id: str | None,
) -> NDArray[np.float32]:
    """Encode one feasible ``(vehicle, task, charger)`` candidate into 12 floats."""
    now = float(obs.now)
    t = task_view.task
    slack = float(t.deadline_min) - float(assignment.finish_min)
    is_late = 0.0 if assignment.on_time else 1.0
    tardy = max(0.0, float(assignment.tardiness_min))
    wait_m = max(0.0, float(assignment.charge_wait_min))
    is_chg = 1.0 if charger_id is not None else 0.0
    finish_delta = max(0.0, float(assignment.finish_min) - now)
    tou = _tariff_price(obs, float(assignment.depart_min)) if is_chg > 0.0 else 0.0
    return np.array(
        [
            (4.0 - float(t.priority)) / 3.0,
            float(np.clip(slack / 120.0, -2.0, 2.0)),
            min(float(assignment.empty_distance_km) / 5.0, 2.0),
            min(float(t.loaded_distance_km) / 10.0, 2.0),
            min(float(assignment.energy_kwh) / 40.0, 2.0),
            min(finish_delta / 120.0, 2.0),
            is_late,
            min(tardy / 60.0, 2.0),
            min(wait_m / 60.0, 2.0),
            is_chg,
            float(assignment.soc_after_pct) / 100.0,
            float(tou),
        ],
        dtype=np.float32,
    )


def flatten_obs_dict(raw: Mapping[str, float]) -> NDArray[np.float32]:
    """Helper for deterministic synthetic feature checks."""
    return np.array([float(v) for _, v in sorted(raw.items())], dtype=np.float32)
