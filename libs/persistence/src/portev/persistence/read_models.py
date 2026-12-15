"""Read-only dashboard queries over master data, KPI results, decisions, and run state."""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, func, insert, select, update

from portev.persistence.commands import ENDED_RUN_STATUSES
from portev.persistence.decision import Command as CommandRow
from portev.persistence.decision import CommandOutbox, DispatchDecision, Plan, UserAction
from portev.persistence.evaluation import ConfigProfile, KpiResult, KpiTaskResult
from portev.persistence.master_data import (
    Charger,
    ChargingStation,
    DataQualityCase,
    DisturbanceDef,
    Scenario,
    TariffPeriod,
    Task,
    Vehicle,
)
from portev.persistence.receipts import ObservationReceipt
from portev.persistence.runtime import (
    ChargeReservation,
    ChargeSession,
    SimEvent,
    SimJob,
    SimRun,
    TaskState,
    VehicleSocLog,
    VehicleState,
)


def _counts_by_scenario(connection: Connection, model: Any) -> dict[str, int]:
    rows = connection.execute(
        select(model.scenario_id, func.count()).group_by(model.scenario_id)
    ).all()
    return {str(row[0]): int(row[1]) for row in rows}


def list_scenarios(
    connection: Connection,
    *,
    load_regime: str | None = None,
) -> list[dict[str, Any]]:
    """Return scenario catalog metadata with master-data entity counts."""
    stmt = select(Scenario).order_by(Scenario.scenario_id)
    if load_regime is not None:
        stmt = stmt.where(Scenario.load_regime == load_regime)
    scenarios = list(connection.execute(stmt).mappings().all())
    if not scenarios:
        return []

    task_counts = _counts_by_scenario(connection, Task)
    vehicle_counts = _counts_by_scenario(connection, Vehicle)
    charger_counts = _counts_by_scenario(connection, Charger)
    station_counts = _counts_by_scenario(connection, ChargingStation)
    disturbance_counts = _counts_by_scenario(connection, DisturbanceDef)
    quality_counts = _counts_by_scenario(connection, DataQualityCase)

    items: list[dict[str, Any]] = []
    for row in scenarios:
        sid = str(row["scenario_id"])
        items.append(
            {
                "scenario_id": sid,
                "seed": int(row["seed"]),
                "load_regime": str(row["load_regime"]),
                "shift_length_min": float(row["shift_length_min"]),
                "release_profile": row["release_profile"],
                "generation_version": str(row["generation_version"]),
                "task_count": task_counts.get(sid, 0),
                "vehicle_count": vehicle_counts.get(sid, 0),
                "charger_count": charger_counts.get(sid, 0),
                "station_count": station_counts.get(sid, 0),
                "disturbance_count": disturbance_counts.get(sid, 0),
                "quality_case_count": quality_counts.get(sid, 0),
            }
        )
    return items


def _nearest_rank(values: Sequence[float], pct: float) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return float(ordered[idx])


def _summary_from_row(
    row: Mapping[Any, Any],
    *,
    run_id: str,
    scenario_id: str,
    load_regime: str,
    policy: str,
    seed: int,
) -> dict[str, Any]:
    p50 = row["replan_latency_p50_ms"]
    p95 = row["replan_latency_p95_ms"]
    mx = row["replan_latency_max_ms"]
    return {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "load_regime": load_regime,
        "policy": policy,
        "seed": seed,
        "task_count": int(row["task_count"]),
        "completed_tasks": int(row["completed_tasks"]),
        "completion_rate_pct": float(row["completion_rate_pct"]),
        "on_time_tasks": int(row["on_time_tasks"]),
        "on_time_completion_rate_pct": float(row["on_time_completion_rate_pct"]),
        "mean_tardiness_min": float(row["mean_tardiness_min"]),
        "p90_tardiness_min": float(row["p90_tardiness_min"]),
        "charging_sessions": int(row["charging_sessions"]),
        "mean_charge_wait_min_per_session": float(row["mean_charge_wait_min_per_session"]),
        "total_charge_queue_min": float(row["total_charge_queue_min"]),
        "total_energy_used_kwh": float(row["total_energy_used_kwh"]),
        "energy_per_completed_task_kwh": float(row["energy_per_completed_task_kwh"]),
        "total_charge_delivered_kwh": float(row["total_charge_delivered_kwh"]),
        "reserve_violations": int(row["reserve_violations"]),
        "unassigned_tasks": int(row["unassigned_tasks"] or 0),
        "energy_cost": float(row["energy_cost"] or 0.0),
        "peak_charge_power_kw": float(row["peak_charge_power_kw"] or 0.0),
        "vehicle_utilization_pct": float(row["vehicle_utilization_pct"] or 0.0),
        "replan_latency_ms": {
            "p50": float(p50) if p50 is not None else None,
            "p95": float(p95) if p95 is not None else None,
            "max": float(mx) if mx is not None else None,
        },
        "quality_handling_rate_pct": float(row["quality_handling_rate_pct"] or 100.0),
    }


def _ref_of(row: Mapping[Any, Any], detail: str) -> dict[str, Any]:
    return {
        "seq": int(row["seq"]),
        "t": float(row["sim_time_min"]),
        "type": str(row["type"]),
        "entity": str(row["entity_id"]),
        "detail": detail,
    }


def _collect_event_refs(
    events: Sequence[Mapping[Any, Any]],
    reserve_by_vehicle: Mapping[str, float],
) -> tuple[dict[str, list[dict[str, Any]]], int]:
    refs: dict[str, list[dict[str, Any]]] = {
        "completed_tasks": [],
        "on_time_tasks": [],
        "tardiness": [],
        "charging_sessions": [],
        "energy": [],
        "reserve_violations": [],
        "unassigned_tasks": [],
        "quality_handling": [],
        "disturbances": [],
    }
    reserve_violations = 0
    for ev in events:
        kind = str(ev["type"])
        payload: Mapping[str, Any] = ev["payload"]
        if kind in ("task.completed", "task.completed_after_shift"):
            tard = float(payload.get("tardiness_min", 0.0))
            kwh = float(payload.get("energy_kwh", 0.0))
            detail = f"Task {payload.get('task_id')} done (tardiness {tard:.1f}m, {kwh:.2f} kWh)"
            ref = _ref_of(ev, detail)
            refs["completed_tasks"].append(ref)
            refs["energy"].append(ref)
            if kind == "task.completed" and bool(payload.get("on_time", False)):
                refs["on_time_tasks"].append(ref)
            if tard > 0.0:
                refs["tardiness"].append(ref)
        elif kind == "charge.ended":
            kwh = float(payload.get("energy_kwh", 0.0))
            wait = float(payload.get("wait_min", 0.0))
            detail = (
                f"{payload.get('vehicle_id')} @ {payload.get('charger_id')} "
                f"+{kwh:.2f} kWh (wait {wait:.1f}m)"
            )
            ref = _ref_of(ev, detail)
            refs["charging_sessions"].append(ref)
            refs["energy"].append(ref)
        elif kind == "task.unassigned":
            detail = f"Task {payload.get('task_id')} unassigned: {payload.get('reason', 'unknown')}"
            refs["unassigned_tasks"].append(_ref_of(ev, detail))
        elif kind.startswith("quality."):
            detail = f"Quality {kind} ({ev['entity_id']})"
            refs["quality_handling"].append(_ref_of(ev, detail))
        elif kind.startswith("disturbance.") or kind == "charger.outage":
            detail = f"Disturbance {kind} ({ev['entity_id']})"
            refs["disturbances"].append(_ref_of(ev, detail))

        if kind in ("vehicle.arrived", "task.completed"):
            vid = str(payload.get("vehicle_id", ev["entity_id"]))
            soc = payload.get("soc_pct")
            threshold = reserve_by_vehicle.get(vid)
            if soc is not None and threshold is not None and float(soc) < threshold - 1e-6:
                reserve_violations += 1
                refs["reserve_violations"].append(
                    _ref_of(ev, f"{vid} SOC {float(soc):.1f}% < reserve {threshold:.1f}%")
                )
    return {k: v[:100] for k, v in refs.items()}, reserve_violations


def _tariff_rate_at(periods: Sequence[Mapping[Any, Any]], minute: float) -> float:
    for period in periods:
        if float(period["start_min"]) <= minute < float(period["end_min"]):
            return float(period["price_per_kwh"])
    return float(periods[-1]["price_per_kwh"]) if periods else 0.8


def run_kpi(connection: Connection, run_id: str) -> dict[str, Any] | None:
    """Return KPI summary, task breakdown, baseline comparison, and clickable event refs."""
    run_row = (
        connection.execute(
            select(
                SimRun.run_id,
                SimRun.scenario_id,
                SimRun.policy_id,
                SimRun.seed,
                SimRun.status,
                SimRun.sim_time_min,
                SimRun.config_version_id,
                Scenario.load_regime,
                Scenario.shift_length_min,
            )
            .join(Scenario, Scenario.scenario_id == SimRun.scenario_id)
            .where(SimRun.run_id == run_id)
        )
        .mappings()
        .first()
    )
    if run_row is None:
        return None

    scenario_id = str(run_row["scenario_id"])
    load_regime = str(run_row["load_regime"])
    policy = str(run_row["policy_id"])
    seed = int(run_row["seed"])
    shift_len = float(run_row["shift_length_min"])
    sim_time_min = float(run_row["sim_time_min"])

    vehicles = list(
        connection.execute(
            select(Vehicle).where(Vehicle.scenario_id == scenario_id).order_by(Vehicle.vehicle_id)
        )
        .mappings()
        .all()
    )
    reserve_by_vehicle = {str(v["vehicle_id"]): float(v["reserve_soc_pct"]) for v in vehicles}

    events = list(
        connection.execute(
            select(
                SimEvent.seq,
                SimEvent.sim_time_min,
                SimEvent.type,
                SimEvent.entity_id,
                SimEvent.payload,
            )
            .where(SimEvent.run_id == run_id)
            .order_by(SimEvent.seq)
        )
        .mappings()
        .all()
    )
    event_refs, counted_reserve_violations = _collect_event_refs(events, reserve_by_vehicle)

    # Load baseline comparison summary when the scenario has a reference `-BASELINE` run.
    baseline_id = f"{scenario_id}-BASELINE"
    baseline_row = (
        connection.execute(
            select(KpiResult, SimRun.policy_id, SimRun.seed)
            .join(SimRun, SimRun.run_id == KpiResult.run_id)
            .where(KpiResult.run_id == baseline_id, KpiResult.scope == "shift")
        )
        .mappings()
        .first()
    )
    baseline_summary = (
        _summary_from_row(
            baseline_row,
            run_id=baseline_id,
            scenario_id=scenario_id,
            load_regime=load_regime,
            policy=str(baseline_row["policy_id"]),
            seed=int(baseline_row["seed"]),
        )
        if baseline_row is not None
        else None
    )

    # Prefer persisted KPI tables when already evaluated.
    stored_summary = (
        connection.execute(
            select(KpiResult).where(KpiResult.run_id == run_id, KpiResult.scope == "shift")
        )
        .mappings()
        .first()
    )
    if stored_summary is not None:
        stored_tasks = (
            connection.execute(
                select(KpiTaskResult)
                .where(KpiTaskResult.run_id == run_id)
                .order_by(KpiTaskResult.task_id)
            )
            .mappings()
            .all()
        )
        task_results = [
            {
                "scenario_id": scenario_id,
                "task_id": str(row["task_id"]),
                "status": str(row["status"]),
                "vehicle_id": row["vehicle_id"],
                "release_min": float(row["release_min"]),
                "deadline_min": float(row["deadline_min"]),
                "task_start_min": (
                    float(row["task_start_min"]) if row["task_start_min"] is not None else None
                ),
                "task_finish_min": (
                    float(row["task_finish_min"]) if row["task_finish_min"] is not None else None
                ),
                "tardiness_min": (
                    float(row["tardiness_min"]) if row["tardiness_min"] is not None else None
                ),
                "on_time": bool(row["on_time"]),
                "charger_id": row["charger_id"],
                "charge_wait_min": float(row["charge_wait_min"]),
                "charge_kwh": float(row["charge_kwh"]),
                "soc_before_pct": (
                    float(row["soc_before_pct"]) if row["soc_before_pct"] is not None else None
                ),
                "soc_after_pct": (
                    float(row["soc_after_pct"]) if row["soc_after_pct"] is not None else None
                ),
                "energy_kwh": float(row["energy_kwh"]),
                "empty_distance_km": float(row["empty_distance_km"]),
            }
            for row in stored_tasks
        ]
        return {
            "run_id": run_id,
            "scenario_id": scenario_id,
            "status": str(run_row["status"]),
            "sim_time_min": sim_time_min,
            "source": "database",
            "summary": _summary_from_row(
                stored_summary,
                run_id=run_id,
                scenario_id=scenario_id,
                load_regime=load_regime,
                policy=policy,
                seed=seed,
            ),
            "task_results": task_results,
            "baseline": baseline_summary,
            "event_refs": event_refs,
        }

    # Live read-model computation directly from committed events/state when `kpi_result` is absent.
    master_tasks = list(
        connection.execute(
            select(Task).where(Task.scenario_id == scenario_id).order_by(Task.task_id)
        )
        .mappings()
        .all()
    )
    task_states = {
        str(r["task_id"]): r
        for r in connection.execute(select(TaskState).where(TaskState.run_id == run_id))
        .mappings()
        .all()
    }

    task_assigned: dict[str, dict[str, Any]] = {}
    task_done: dict[str, dict[str, Any]] = {}
    task_unassigned: set[str] = set()
    depart_energy_by_vehicle: dict[str, float] = defaultdict(float)
    charge_sessions: list[dict[str, Any]] = []
    vehicle_busy_min: dict[str, float] = defaultdict(float)
    vehicle_soc_before_task: dict[str, float] = {}
    total_drive_energy_kwh = 0.0

    for ev in events:
        kind = str(ev["type"])
        p: Mapping[str, Any] = ev["payload"]
        if kind == "vehicle.idle":
            vehicle_soc_before_task.setdefault(str(ev["entity_id"]), float(p.get("soc_pct", 0.0)))
        elif kind == "task.assigned":
            task_assigned[str(p["task_id"])] = dict(p)
        elif kind == "task.unassigned":
            task_unassigned.add(str(p["task_id"]))
        elif kind == "vehicle.departed":
            vid = str(p["vehicle_id"])
            vehicle_soc_before_task[vid] = float(p.get("soc_pct", 0.0))
            depart_t = float(p.get("depart_min", ev["t"] if "t" in ev else ev["sim_time_min"]))
            arrive_t = float(p.get("arrive_min", depart_t))
            vehicle_busy_min[vid] += max(0.0, arrive_t - depart_t)
        elif kind == "vehicle.arrived":
            vid = str(p["vehicle_id"])
            vehicle_soc_before_task[vid] = float(p.get("soc_pct", 0.0))
            if p.get("task_id") is None:
                # Empty deadhead leg energy tracked via distance if needed.
                depart_energy_by_vehicle[vid] += float(p.get("distance_km", 0.0))
        elif kind in ("task.completed", "task.completed_after_shift"):
            tid = str(p["task_id"])
            task_done[tid] = {"kind": kind, **dict(p)}
            total_drive_energy_kwh += float(p.get("energy_kwh", 0.0))
        elif kind == "charge.ended":
            charge_sessions.append(dict(p))
            vid = str(p["vehicle_id"])
            vehicle_busy_min[vid] += max(0.0, float(p["end_min"]) - float(p["start_min"]))

    chargers = {
        str(r["charger_id"]): float(r["power_kw"])
        for r in connection.execute(select(Charger).where(Charger.scenario_id == scenario_id))
        .mappings()
        .all()
    }
    tariff_rows: Sequence[Mapping[Any, Any]] = []
    if run_row["config_version_id"] is not None:
        tariff_rows = list(
            connection.execute(
                select(TariffPeriod)
                .where(TariffPeriod.config_version_id == run_row["config_version_id"])
                .order_by(TariffPeriod.seq)
            )
            .mappings()
            .all()
        )
    if not tariff_rows:
        # Check whether the database already stores a baseline tariff profile.
        any_cfg = connection.execute(
            select(ConfigProfile.config_version_id).order_by(ConfigProfile.version).limit(1)
        ).scalar_one_or_none()
        if any_cfg is not None:
            tariff_rows = list(
                connection.execute(
                    select(TariffPeriod)
                    .where(TariffPeriod.config_version_id == any_cfg)
                    .order_by(TariffPeriod.seq)
                )
                .mappings()
                .all()
            )

    task_results: list[dict[str, Any]] = []
    tardiness_values: list[float] = []
    completed_energy_sum = 0.0
    for mt in master_tasks:
        tid = str(mt["task_id"])
        release_min = float(mt["release_min"])
        deadline_min = float(mt["deadline_min"])
        done = task_done.get(tid)
        st = task_states.get(tid)
        if done is not None:
            status_str = (
                "completed"
                if done["kind"] == "task.completed" and float(done["finish_min"]) <= shift_len
                else "completed_after_shift"
            )
            t_start = float(done["start_min"])
            t_finish = max(t_start, float(done["finish_min"]))
            tard = max(0.0, float(done.get("tardiness_min", t_finish - deadline_min)))
            on_time = bool(done.get("on_time", t_finish <= deadline_min))
            kwh = max(0.0, float(done.get("energy_kwh", 0.0)))
            if status_str == "completed":
                completed_energy_sum += kwh
            tardiness_values.append(tard)
            task_results.append(
                {
                    "scenario_id": scenario_id,
                    "task_id": tid,
                    "status": status_str,
                    "vehicle_id": str(done["vehicle_id"]),
                    "release_min": release_min,
                    "deadline_min": deadline_min,
                    "task_start_min": t_start,
                    "task_finish_min": t_finish,
                    "tardiness_min": tard,
                    "on_time": on_time,
                    "charger_id": None,
                    "charge_wait_min": 0.0,
                    "charge_kwh": 0.0,
                    "soc_before_pct": None,
                    "soc_after_pct": None,
                    "energy_kwh": kwh,
                    "empty_distance_km": 0.0,
                }
            )
        else:
            is_unassigned = tid in task_unassigned or bool(st and st["status"] == "unassigned")
            veh = (
                st["vehicle_id"] if st is not None else task_assigned.get(tid, {}).get("vehicle_id")
            )
            if is_unassigned and veh is None:
                tardiness_values.append(max(0.0, max(sim_time_min, shift_len) - deadline_min))
            else:
                tardiness_values.append(max(0.0, sim_time_min - deadline_min))
            task_results.append(
                {
                    "scenario_id": scenario_id,
                    "task_id": tid,
                    "status": "unassigned_no_feasible_vehicle",
                    "vehicle_id": veh,
                    "release_min": release_min,
                    "deadline_min": deadline_min,
                    "task_start_min": None,
                    "task_finish_min": None,
                    "tardiness_min": None,
                    "on_time": False,
                    "charger_id": None,
                    "charge_wait_min": 0.0,
                    "charge_kwh": 0.0,
                    "soc_before_pct": None,
                    "soc_after_pct": None,
                    "energy_kwh": 0.0,
                    "empty_distance_km": 0.0,
                }
            )

    task_count = len(task_results)
    completed_tasks = sum(1 for r in task_results if r["status"] == "completed")
    on_time_tasks = sum(
        1 for r in task_results if r["status"] == "completed" and bool(r["on_time"])
    )
    unassigned_count = len(task_unassigned)

    total_queue_min = sum(max(0.0, float(s.get("wait_min", 0.0))) for s in charge_sessions)
    total_charged_kwh = sum(max(0.0, float(s.get("energy_kwh", 0.0))) for s in charge_sessions)
    mean_wait = total_queue_min / len(charge_sessions) if charge_sessions else 0.0
    energy_cost = sum(
        float(s.get("energy_kwh", 0.0))
        * _tariff_rate_at(tariff_rows, 0.5 * (float(s["start_min"]) + float(s["end_min"])))
        for s in charge_sessions
    )

    # Peak simultaneous charging power across charge sessions.
    points: list[tuple[float, float]] = []
    for sess in charge_sessions:
        kw = chargers.get(str(sess["charger_id"]), 120.0)
        points.append((float(sess["start_min"]), kw))
        points.append((float(sess["end_min"]), -kw))
    points.sort(key=lambda pair: (pair[0], pair[1]))
    running_kw = 0.0
    peak_kw = 0.0
    for _, delta in points:
        running_kw = max(0.0, running_kw + delta)
        peak_kw = max(peak_kw, running_kw)

    compute_times = [
        float(val)
        for val in connection.execute(
            select(DispatchDecision.compute_ms).where(DispatchDecision.run_id == run_id)
        ).scalars()
    ]
    replan_latency = (
        {
            "p50": round(_nearest_rank(compute_times, 50.0), 3),
            "p95": round(_nearest_rank(compute_times, 95.0), 3),
            "max": round(max(compute_times), 3),
        }
        if compute_times
        else {"p50": None, "p95": None, "max": None}
    )

    denom_min = max(1.0, sim_time_min) * max(1, len(vehicles))
    utilization_pct = min(100.0, (sum(vehicle_busy_min.values()) / denom_min) * 100.0)

    planted_quality = (
        connection.execute(
            select(func.count())
            .select_from(DataQualityCase)
            .where(DataQualityCase.scenario_id == scenario_id)
        ).scalar_one()
        or 0
    )
    receipt_count = (
        connection.execute(
            select(func.count())
            .select_from(ObservationReceipt)
            .where(ObservationReceipt.run_id == run_id)
        ).scalar_one()
        or 0
    )
    handled_quality = len(event_refs["quality_handling"]) + int(receipt_count)
    total_quality_denom = int(planted_quality) + int(receipt_count)
    quality_rate = (
        min(100.0, (handled_quality / total_quality_denom) * 100.0)
        if total_quality_denom > 0
        else 100.0
    )

    live_summary = {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "load_regime": load_regime,
        "policy": policy,
        "seed": seed,
        "task_count": task_count,
        "completed_tasks": completed_tasks,
        "completion_rate_pct": round((completed_tasks / task_count) * 100.0, 1)
        if task_count
        else 0.0,
        "on_time_tasks": on_time_tasks,
        "on_time_completion_rate_pct": round((on_time_tasks / task_count) * 100.0, 1)
        if task_count
        else 0.0,
        "mean_tardiness_min": round(sum(tardiness_values) / len(tardiness_values), 3)
        if tardiness_values
        else 0.0,
        "p90_tardiness_min": round(_nearest_rank(tardiness_values, 90.0), 3)
        if tardiness_values
        else 0.0,
        "charging_sessions": len(charge_sessions),
        "mean_charge_wait_min_per_session": round(mean_wait, 3),
        "total_charge_queue_min": round(total_queue_min, 3),
        "total_energy_used_kwh": round(total_drive_energy_kwh, 3),
        "energy_per_completed_task_kwh": round(completed_energy_sum / completed_tasks, 4)
        if completed_tasks
        else 0.0,
        "total_charge_delivered_kwh": round(total_charged_kwh, 3),
        "reserve_violations": counted_reserve_violations,
        "unassigned_tasks": unassigned_count,
        "energy_cost": round(energy_cost, 3),
        "peak_charge_power_kw": round(peak_kw, 3),
        "vehicle_utilization_pct": round(utilization_pct, 2),
        "replan_latency_ms": replan_latency,
        "quality_handling_rate_pct": round(quality_rate, 2),
    }

    return {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "status": str(run_row["status"]),
        "sim_time_min": sim_time_min,
        "source": "live_events",
        "summary": live_summary,
        "task_results": task_results,
        "baseline": baseline_summary,
        "event_refs": event_refs,
    }


def run_decisions(
    connection: Connection,
    run_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    trigger: str | None = None,
    vehicle_id: str | None = None,
    task_id: str | None = None,
    order: str = "asc",
) -> dict[str, Any] | None:
    """Return paginated dispatch decisions with rationale and excluded candidates."""
    exists = connection.execute(
        select(SimRun.run_id).where(SimRun.run_id == run_id)
    ).scalar_one_or_none()
    if exists is None:
        return None

    filters: list[Any] = [DispatchDecision.run_id == run_id]
    if trigger is not None:
        filters.append(DispatchDecision.trigger == trigger)
    if vehicle_id is not None:
        filters.append(DispatchDecision.vehicle_id == vehicle_id)
    if task_id is not None:
        filters.append(DispatchDecision.task_id == task_id)

    total = (
        connection.execute(
            select(func.count()).select_from(DispatchDecision).where(*filters)
        ).scalar_one()
        or 0
    )
    order_col = (
        DispatchDecision.decision_seq.desc()
        if order == "desc"
        else DispatchDecision.decision_seq.asc()
    )
    rows = (
        connection.execute(
            select(DispatchDecision).where(*filters).order_by(order_col).offset(offset).limit(limit)
        )
        .mappings()
        .all()
    )
    items = [
        {
            "run_id": str(row["run_id"]),
            "decision_seq": int(row["decision_seq"]),
            "plan_id": row["plan_id"],
            "sim_time_min": float(row["sim_time_min"]),
            "trigger": str(row["trigger"]),
            "action_type": str(row["action_type"]),
            "task_id": row["task_id"],
            "vehicle_id": row["vehicle_id"],
            "charger_id": row["charger_id"],
            "rationale": str(row["rationale"]),
            "candidates": list(row["candidates"]),
            "objective_value": (
                float(row["objective_value"]) if row["objective_value"] is not None else None
            ),
            "compute_ms": float(row["compute_ms"]),
            "inputs_hash": str(row["inputs_hash"]),
        }
        for row in rows
    ]
    return {
        "run_id": run_id,
        "total": int(total),
        "offset": offset,
        "limit": limit,
        "items": items,
    }


def _range_bounds(value: Any) -> tuple[float, float]:
    lower = getattr(value, "lower", None)
    upper = getattr(value, "upper", None)
    if lower is not None and upper is not None:
        return float(lower), float(upper)
    return float(value[0]), float(value[1])


def run_state(connection: Connection, run_id: str) -> dict[str, Any] | None:
    """Return committed runtime read models (vehicles, tasks, reservations, sessions, SOC log)."""
    run_row = (
        connection.execute(
            select(
                SimRun.run_id,
                SimRun.scenario_id,
                SimRun.status,
                SimRun.sim_time_min,
                SimRun.last_event_seq,
                SimRun.revision,
            ).where(SimRun.run_id == run_id)
        )
        .mappings()
        .first()
    )
    if run_row is None:
        return None

    vehicles = [
        {
            "vehicle_id": str(r["vehicle_id"]),
            "node_id": r["node_id"],
            "activity": str(r["activity"]),
            "current_task_id": r["current_task_id"],
            "target_node": r["target_node"],
            "path": r["path"],
            "move_t0": float(r["move_t0"]) if r["move_t0"] is not None else None,
            "move_t1": float(r["move_t1"]) if r["move_t1"] is not None else None,
            "soc_pct": float(r["soc_pct"]),
            "free_from_min": float(r["free_from_min"]),
            "quality_status": str(r["quality_status"]),
            "updated_seq": int(r["updated_seq"]),
        }
        for r in connection.execute(
            select(VehicleState)
            .where(VehicleState.run_id == run_id)
            .order_by(VehicleState.vehicle_id)
        )
        .mappings()
        .all()
    ]

    tasks = [
        {
            "task_id": str(r["task_id"]),
            "vehicle_id": r["vehicle_id"],
            "status": str(r["status"]),
            "plan_version": int(r["plan_version"]) if r["plan_version"] is not None else None,
            "planned_start_min": (
                float(r["planned_start_min"]) if r["planned_start_min"] is not None else None
            ),
            "planned_finish_min": (
                float(r["planned_finish_min"]) if r["planned_finish_min"] is not None else None
            ),
            "actual_start_min": (
                float(r["actual_start_min"]) if r["actual_start_min"] is not None else None
            ),
            "actual_finish_min": (
                float(r["actual_finish_min"]) if r["actual_finish_min"] is not None else None
            ),
            "tardiness_min": float(r["tardiness_min"]) if r["tardiness_min"] is not None else None,
            "on_time": bool(r["on_time"]) if r["on_time"] is not None else None,
        }
        for r in connection.execute(
            select(TaskState).where(TaskState.run_id == run_id).order_by(TaskState.task_id)
        )
        .mappings()
        .all()
    ]

    reservations = []
    for r in (
        connection.execute(
            select(ChargeReservation)
            .where(ChargeReservation.run_id == run_id)
            .order_by(ChargeReservation.charger_id, ChargeReservation.reservation_id)
        )
        .mappings()
        .all()
    ):
        start_min, end_min = _range_bounds(r["period"])
        reservations.append(
            {
                "reservation_id": str(r["reservation_id"]),
                "vehicle_id": str(r["vehicle_id"]),
                "charger_id": str(r["charger_id"]),
                "start_min": start_min,
                "end_min": end_min,
                "status": str(r["status"]),
                "energy_kwh": float(r["energy_kwh"]),
                "plan_version": int(r["plan_version"]),
            }
        )

    charge_sessions = [
        {
            "session_id": str(r["session_id"]),
            "vehicle_id": str(r["vehicle_id"]),
            "charger_id": str(r["charger_id"]),
            "arrive_min": float(r["arrive_min"]),
            "start_min": float(r["start_min"]),
            "end_min": float(r["end_min"]),
            "wait_min": float(r["wait_min"]),
            "energy_kwh": float(r["energy_kwh"]),
            "soc_before_pct": float(r["soc_before_pct"]),
            "soc_after_pct": float(r["soc_after_pct"]),
        }
        for r in connection.execute(
            select(ChargeSession)
            .where(ChargeSession.run_id == run_id)
            .order_by(ChargeSession.start_min, ChargeSession.session_id)
        )
        .mappings()
        .all()
    ]

    soc_log = [
        {
            "vehicle_id": str(r["vehicle_id"]),
            "seq": int(r["seq"]),
            "sim_time_min": float(r["sim_time_min"]),
            "soc_pct": float(r["soc_pct"]),
            "energy_delta_kwh": float(r["energy_delta_kwh"]),
        }
        for r in connection.execute(
            select(VehicleSocLog)
            .where(VehicleSocLog.run_id == run_id)
            .order_by(VehicleSocLog.seq, VehicleSocLog.vehicle_id)
        )
        .mappings()
        .all()
    ]

    return {
        "run_id": str(run_row["run_id"]),
        "scenario_id": str(run_row["scenario_id"]),
        "status": str(run_row["status"]),
        "sim_time_min": float(run_row["sim_time_min"]),
        "last_event_seq": int(run_row["last_event_seq"]),
        "revision": int(run_row["revision"]),
        "vehicles": vehicles,
        "tasks": tasks,
        "reservations": reservations,
        "charge_sessions": charge_sessions,
        "soc_log": soc_log,
    }


def run_plans(connection: Connection, run_id: str) -> dict[str, Any] | None:
    """Return proposed and historical plans together with their dispatch decisions."""
    run_row = (
        connection.execute(
            select(SimRun.run_id, SimRun.revision, SimRun.status).where(SimRun.run_id == run_id)
        )
        .mappings()
        .first()
    )
    if run_row is None:
        return None

    plan_rows = (
        connection.execute(
            select(Plan).where(Plan.run_id == run_id).order_by(Plan.plan_version.desc()).limit(50)
        )
        .mappings()
        .all()
    )
    dec_rows = (
        connection.execute(
            select(DispatchDecision)
            .where(DispatchDecision.run_id == run_id)
            .order_by(DispatchDecision.decision_seq.desc())
            .limit(200)
        )
        .mappings()
        .all()
    )
    dec_by_plan: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in dec_rows:
        pid = d["plan_id"]
        if pid is not None:
            dec_by_plan[str(pid)].append(
                {
                    "decision_seq": int(d["decision_seq"]),
                    "sim_time_min": float(d["sim_time_min"]),
                    "trigger": str(d["trigger"]),
                    "action_type": str(d["action_type"]),
                    "task_id": d["task_id"],
                    "vehicle_id": d["vehicle_id"],
                    "charger_id": d["charger_id"],
                    "rationale": str(d["rationale"]),
                    "candidates": list(d["candidates"]),
                    "compute_ms": float(d["compute_ms"]),
                }
            )

    items = [
        {
            "plan_id": str(p["plan_id"]),
            "run_id": str(p["run_id"]),
            "plan_version": int(p["plan_version"]),
            "base_revision": int(p["base_revision"]),
            "policy_id": str(p["policy_id"]),
            "status": str(p["status"]),
            "objective_value": (
                float(p["objective_value"]) if p["objective_value"] is not None else None
            ),
            "kpi_predicted": p["kpi_predicted"],
            "decisions": list(reversed(dec_by_plan.get(str(p["plan_id"]), []))),
        }
        for p in plan_rows
    ]
    return {
        "run_id": str(run_row["run_id"]),
        "run_revision": int(run_row["revision"]),
        "run_status": str(run_row["status"]),
        "items": items,
    }


def propose_plan(
    connection: Connection, *, run_id: str, policy_id: str | None = None
) -> dict[str, Any]:
    """Create a reviewable `proposed` plan snapshot at the run's current revision."""
    run_row = (
        connection.execute(
            select(
                SimRun.run_id,
                SimRun.policy_id,
                SimRun.revision,
                SimRun.status,
                SimRun.last_event_seq,
            )
            .where(SimRun.run_id == run_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if run_row is None:
        raise LookupError(f"Run {run_id!r} does not exist.")
    if str(run_row["status"]) in ENDED_RUN_STATUSES:
        raise RuntimeError(f"Run {run_id!r} has already ended as {run_row['status']!r}.")

    max_ver = (
        connection.execute(
            select(func.max(Plan.plan_version)).where(Plan.run_id == run_id)
        ).scalar_one()
        or 0
    )
    next_ver = int(max_ver) + 1
    rev = int(run_row["revision"])
    plan_id = f"{run_id}:REV{rev}-V{next_ver}"
    connection.execute(
        insert(Plan).values(
            plan_id=plan_id,
            run_id=run_id,
            plan_version=next_ver,
            base_revision=rev,
            policy_id=policy_id or str(run_row["policy_id"]),
            status="proposed",
            objective_value=None,
            kpi_predicted={"as_of_seq": int(run_row["last_event_seq"])},
        )
    )
    return {
        "plan_id": plan_id,
        "run_id": run_id,
        "plan_version": next_ver,
        "base_revision": rev,
        "policy_id": policy_id or str(run_row["policy_id"]),
        "status": "proposed",
        "objective_value": None,
        "kpi_predicted": {"as_of_seq": int(run_row["last_event_seq"])},
        "decisions": [],
    }


def decide_plan(
    connection: Connection,
    *,
    run_id: str,
    plan_id: str,
    actor: str,
    action: str,
    expected_revision: int,
    reason: str | None,
    modifications: dict[str, Any] | None,
) -> dict[str, Any]:
    """Approve, modify, or reject a plan with revision check and `user_action` audit."""
    run_row = (
        connection.execute(
            select(SimRun.run_id, SimRun.revision, SimRun.status)
            .where(SimRun.run_id == run_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if run_row is None:
        raise LookupError(f"Run {run_id!r} does not exist.")
    if str(run_row["status"]) in ENDED_RUN_STATUSES:
        raise RuntimeError(f"Run {run_id!r} has already ended as {run_row['status']!r}.")

    plan_row = (
        connection.execute(
            select(Plan).where(Plan.run_id == run_id, Plan.plan_id == plan_id).with_for_update()
        )
        .mappings()
        .first()
    )
    if plan_row is None:
        raise KeyError(f"Plan {plan_id!r} does not exist on run {run_id!r}.")

    current_revision = int(run_row["revision"])
    if expected_revision != current_revision or int(plan_row["base_revision"]) != current_revision:
        raise ValueError(
            f"Stale revision: expected {expected_revision}, plan base "
            f"{plan_row['base_revision']}, run is at {current_revision}."
        )
    if str(plan_row["status"]) != "proposed":
        raise RuntimeError(
            f"Plan {plan_id!r} is already {plan_row['status']!r} and cannot be decided again."
        )

    new_plan_status = "rejected" if action == "reject" else "approved"
    connection.execute(update(Plan).where(Plan.plan_id == plan_id).values(status=new_plan_status))
    next_revision = current_revision + 1
    connection.execute(update(SimRun).where(SimRun.run_id == run_id).values(revision=next_revision))

    action_id = f"UA-{uuid.uuid4().hex[:12].upper()}"
    created_at = datetime.now().astimezone()
    connection.execute(
        insert(UserAction).values(
            action_id=action_id,
            run_id=run_id,
            actor=actor,
            action=action,
            target=plan_id,
            reason=reason,
            diff=modifications,
            created_at=created_at,
        )
    )
    return {
        "action_id": action_id,
        "plan_id": plan_id,
        "run_id": run_id,
        "action": action,
        "plan_status": new_plan_status,
        "revision": next_revision,
        "actor": actor,
        "reason": reason,
        "diff": modifications,
        "created_at": created_at,
    }


def run_audit(connection: Connection, run_id: str, *, limit: int = 100) -> dict[str, Any] | None:
    """Return unified audit trail: commands, user actions, observation receipts, and recent jobs."""
    exists = connection.execute(
        select(SimRun.run_id).where(SimRun.run_id == run_id)
    ).scalar_one_or_none()
    if exists is None:
        return None

    cmd_rows = (
        connection.execute(
            select(CommandRow, CommandOutbox.status.label("outbox_status"))
            .outerjoin(CommandOutbox, CommandOutbox.command_id == CommandRow.command_id)
            .where(CommandRow.run_id == run_id)
            .order_by(CommandRow.created_at.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    commands = []
    for row in cmd_rows:
        payload: Mapping[str, Any] = row["payload"]
        result: Mapping[str, Any] = row["result"] or {}
        commands.append(
            {
                "command_id": str(row["command_id"]),
                "actor": str(row["actor"]),
                "expected_revision": int(row["expected_revision"]),
                "action": str(payload.get("action", "")),
                "args": dict(payload.get("args") or {}),
                "status": str(row["status"]),
                "outbox_status": str(row["outbox_status"] or row["status"]),
                "revision": result.get("revision"),
                "error": result.get("error"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    ua_rows = (
        connection.execute(
            select(UserAction)
            .where(UserAction.run_id == run_id)
            .order_by(UserAction.created_at.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    user_actions = [
        {
            "action_id": str(r["action_id"]),
            "actor": str(r["actor"]),
            "action": str(r["action"]),
            "target": str(r["target"]),
            "reason": r["reason"],
            "diff": r["diff"],
            "created_at": r["created_at"],
        }
        for r in ua_rows
    ]

    obs_rows = (
        connection.execute(
            select(ObservationReceipt)
            .where(ObservationReceipt.run_id == run_id)
            .order_by(ObservationReceipt.receipt_id.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    observation_receipts = [
        {
            "receipt_id": int(r["receipt_id"]),
            "source": str(r["source"]),
            "event_id": str(r["event_id"]),
            "entity_id": str(r["entity_id"]),
            "field": str(r["field"]),
            "outcome": str(r["outcome"]),
            "before_value": r["before_value"],
            "after_value": r["after_value"],
        }
        for r in obs_rows
    ]

    job_rows = (
        connection.execute(
            select(SimJob)
            .where(SimJob.run_id == run_id)
            .order_by(SimJob.created_at.desc())
            .limit(20)
        )
        .mappings()
        .all()
    )
    jobs_list = [
        {
            "job_id": str(r["job_id"]),
            "op": str(r["op"]),
            "status": str(r["status"]),
            "sim_time_min": float(r["sim_time_min"]),
            "failure": r["failure"],
            "error": r["error"],
            "created_at": r["created_at"],
            "finished_at": r["finished_at"],
        }
        for r in job_rows
    ]

    return {
        "run_id": run_id,
        "commands": commands,
        "user_actions": user_actions,
        "observation_receipts": observation_receipts,
        "jobs": jobs_list,
    }
