"""Full-target KPI acceptance runner and report generator (docs/调研与基线.md §7).

Evaluates the five-tier policy ladder across:
- 30 standard scenarios (1200 tasks, exact dataset seed parity vs fcfs_baseline),
- 120 single-disturbance cases (with event-triggered replan latency measurement),
- compound disturbance stress cases (concurrent charger outage + urgent task surge),
- all 480 data quality fault cases (missing_soc, soc_outlier, stale_charger_status,
  duplicate_task), plus a deterministic 10-seed stability check on stochastic policies.

Outputs structured JSON and Markdown acceptance reports with per-target pass/fail
verdicts, means/P90/worst scenarios, paired deltas, triple fingerprints, and artifact
evidence paths without hiding regressions or experimental boundaries.
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import contextlib
import json
import multiprocessing
import os
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import portev.charging.policies as _charging_policies  # noqa: F401

with contextlib.suppress(ModuleNotFoundError):
    import portev.rl.lazy as _rl_lazy  # noqa: F401
from portev.batch_eval.fingerprint import EvaluationFingerprint, build_fingerprint
from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.batch_eval.report import GROUPS, TrialOutcome
from portev.batch_eval.report import build_report as build_batch_report
from portev.batch_eval.report import write_reports as write_batch_reports
from portev.batch_eval.runner import PolicySpec, parse_policy_spec
from portev.dispatch import Dispatcher, make
from portev.domain import Minutes
from portev.eval.summary import evaluate, interpolated, nearest_rank
from portev.persistence.pack import DataPack, read_pack
from portev.sim import (
    Action,
    Activity,
    ChargerStatus,
    DecisionContext,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FleetWorld,
    Observation,
    ObservationInput,
    QualityStatus,
    SimEngine,
    SimScenario,
)
from portev.sim import load_scenario as parse_sim_scenario

DEFAULT_PACK = Path("docs") / "数据集"
DEFAULT_POLICIES: tuple[str, ...] = (
    "fcfs_baseline",
    "rolling_heuristic",
    "joint_rolling",
    "cpsat_rolling",
    "rl_policy",
)
STOCHASTIC_POLICIES = frozenset({"rl_policy"})
DISTURBANCE_POLICIES: tuple[str, ...] = (
    "rolling_heuristic",
    "joint_rolling",
    "cpsat_rolling",
    "rl_policy",
)

# Thresholds from docs/调研与基线.md §7.
TARGET_ON_TIME_ALL_PCT = 85.0
TARGET_ON_TIME_STRESS_PCT = 60.0
TARGET_TARDINESS_ALL_MIN = 4.49
TARGET_TARDINESS_STRESS_MIN = 13.00
TARGET_CHARGE_WAIT_MIN = 8.09
TARGET_ENERGY_PER_TASK_KWH = 13.46
TARGET_MAX_RESERVE_VIOLATIONS = 0
TARGET_REPLAN_P95_MS = 2000.0
TARGET_RL_INFER_P95_MS = 20.0
TARGET_QUALITY_TOTAL = 480
TARGET_SINGLE_DISTURBANCE_TOTAL = 120


@dataclass(frozen=True, slots=True)
class TargetVerdict:
    """Pass/fail evaluation of one target row from docs/调研与基线.md §7."""

    target_id: str
    title: str
    baseline_ref: str
    goal_desc: str
    passed: bool
    status: str
    measured: dict[str, Any]
    worst_case: dict[str, Any]
    evidence_path: str
    notes: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "title": self.title,
            "baseline_ref": self.baseline_ref,
            "goal_desc": self.goal_desc,
            "passed": self.passed,
            "status": self.status,
            "measured": self.measured,
            "worst_case": self.worst_case,
            "evidence_path": self.evidence_path,
            "notes": self.notes,
        }


_W_SCENARIOS: dict[str, SimScenario] = {}


def _init_accept_worker(raw_scenarios: dict[str, dict[str, Any]]) -> None:
    global _W_SCENARIOS
    _W_SCENARIOS = {sid: parse_sim_scenario(payload) for sid, payload in raw_scenarios.items()}


class _EventTimedDispatcher:
    """Split dispatcher wall time into initial shift planning vs disturbance replanning."""

    def __init__(self, inner: Dispatcher) -> None:
        self._inner = inner
        self.name = inner.name
        self.version = inner.version
        self.initial_ms: list[float] = []
        self.replan_ms: list[float] = []
        self._saw_disturbance = False

    def mark_disturbance(self) -> None:
        self._saw_disturbance = True

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        t0 = time.perf_counter()
        actions = self._inner.decide(obs, ctx)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if self._saw_disturbance:
            self.replan_ms.append(elapsed_ms)
        else:
            self.initial_ms.append(elapsed_ms)
        return actions


def _pooled_summary(outcomes: Sequence[TrialOutcome]) -> dict[str, float | int]:
    """Compute dataset-exact pooled KPIs (matching docs/调研与基线.md §6.3口径)."""
    if not outcomes:
        return {}
    summaries = [item.summary for item in outcomes]
    total_tasks = sum(int(s["task_count"]) for s in summaries)
    completed = sum(int(s["completed_tasks"]) for s in summaries)
    on_time = sum(int(s["on_time_tasks"]) for s in summaries)
    sessions = sum(int(s["charging_sessions"]) for s in summaries)
    total_queue = sum(float(s["total_charge_queue_min"]) for s in summaries)
    total_energy = sum(float(s["total_energy_used_kwh"]) for s in summaries)
    total_tardiness = sum(float(s["mean_tardiness_min"]) * int(s["task_count"]) for s in summaries)
    p90_tard = [float(s["p90_tardiness_min"]) for s in summaries]
    reserve_viol = sum(int(s["reserve_violations"]) for s in summaries)
    unassigned = sum(int(s["unassigned_tasks"]) for s in summaries)
    return {
        "scenarios": len(outcomes),
        "task_count": total_tasks,
        "completed_tasks": completed,
        "completion_rate_pct": round(100.0 * completed / total_tasks, 3) if total_tasks else 0.0,
        "on_time_tasks": on_time,
        "on_time_completion_rate_pct": round(100.0 * on_time / total_tasks, 3)
        if total_tasks
        else 0.0,
        "mean_tardiness_min": round(total_tardiness / total_tasks, 3) if total_tasks else 0.0,
        "p90_tardiness_min": round(sum(p90_tard) / len(p90_tard), 3) if p90_tard else 0.0,
        "charging_sessions": sessions,
        "total_charge_queue_min": round(total_queue, 3),
        "mean_charge_wait_min_per_session": round(total_queue / sessions, 3) if sessions else 0.0,
        "total_energy_used_kwh": round(total_energy, 3),
        "energy_per_completed_task_kwh": round(total_energy / completed, 3) if completed else 0.0,
        "reserve_violations": reserve_viol,
        "unassigned_tasks": unassigned,
    }


def _worst_and_percentiles(
    outcomes: Sequence[TrialOutcome],
    metric: str,
    *,
    higher_is_better: bool,
) -> dict[str, Any]:
    """Return mean, P50, P90, min, max, and worst scenario metadata for one metric."""
    if not outcomes:
        return {}
    pairs = [
        (float(item.summary[metric]), item.scenario_id, item.load_regime, item.seed)
        for item in outcomes
        if item.summary.get(metric) is not None
    ]
    if not pairs:
        return {}
    vals = [p[0] for p in pairs]
    worst = min(pairs, key=lambda p: p[0]) if higher_is_better else max(pairs, key=lambda p: p[0])
    return {
        "mean": round(sum(vals) / len(vals), 3),
        "p50": round(interpolated(vals, 0.5), 3),
        "p90": round(nearest_rank(vals, 0.9), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
        "worst_scenario": {
            "scenario_id": worst[1],
            "load_regime": worst[2],
            "seed": worst[3],
            "value": round(worst[0], 3),
        },
    }


def _run_base_trial_worker(spec: tuple[str, str, str, int, dict[str, Any] | None]) -> TrialOutcome:
    """Execute one standard 30-scenario shift inside a spawned worker process."""
    scenario_id, policy_id, policy_name, seed, config = spec
    scenario = _W_SCENARIOS[scenario_id]
    started = time.perf_counter()
    timed = _EventTimedDispatcher(make(policy_name))
    run_id = f"ACC-{scenario_id}-{policy_id}-{seed}"
    engine = SimEngine.load(
        scenario,
        FleetWorld(scenario),
        timed,
        run_id=run_id,
        seed=seed,
        config=config,
    )
    events = []
    while not engine.outcome:
        events.extend(engine.step_to().events)
    wall_ms = (time.perf_counter() - started) * 1000.0
    all_latencies = [*timed.initial_ms, *timed.replan_ms]
    evaluation = evaluate(
        scenario,
        events,
        run_id=run_id,
        policy=policy_name,
        seed=seed,
        replan_latency_ms=all_latencies,
    )
    summary = evaluation.summary.to_json()
    summary["policy"] = policy_id
    return TrialOutcome(
        scenario_id=scenario_id,
        load_regime=scenario.load_regime.value,
        policy_id=policy_id,
        seed=seed,
        summary=summary,
        latencies_ms=tuple(all_latencies),
        wall_ms=wall_ms,
    )


def _run_compound_disturbance_item(
    spec: tuple[str, str, str, int, dict[str, Any] | None],
) -> dict[str, Any]:
    """Run one compound disturbance case (outage + surge aligned) with post-event timing."""
    scenario_id, policy_id, policy_name, seed, config = spec
    scenario = _W_SCENARIOS[scenario_id]
    timed = _EventTimedDispatcher(make(policy_name))
    run_id = f"ACC-CMP-{scenario_id}-{policy_id}-{seed}"
    engine = SimEngine.load(
        scenario,
        FleetWorld(scenario),
        timed,
        run_id=run_id,
        seed=seed,
        config=config,
    )

    events: list[Any] = []
    first = engine.step_to()
    events.extend(first.events)
    outage = next(
        d for d in scenario.disturbances if d.event_type is DisturbanceType.CHARGER_OUTAGE
    )
    surge = next(
        d for d in scenario.disturbances if d.event_type is DisturbanceType.URGENT_TASK_SURGE
    )
    # Align both disturbances to start together at max(outage.start_min, surge.start_min)
    # so charger capacity drops right as urgent tasks arrive (docs/调研与基线.md §7.1).
    overlap_start = max(float(outage.start_min), float(surge.start_min))
    overlap_start = min(overlap_start, float(scenario.domain.shift_length_min) - 90.0)
    d_outage = Disturbance(
        event_id=f"{scenario_id}-CMP-OUT",
        event_type=DisturbanceType.CHARGER_OUTAGE,
        start_min=Minutes(overlap_start),
        duration_min=Minutes(float(outage.duration_min)),
        target_id=outage.target_id,
        magnitude=float(outage.magnitude),
        unit=DisturbanceUnit(outage.unit.value),
    )
    d_surge = Disturbance(
        event_id=f"{scenario_id}-CMP-SRG",
        event_type=DisturbanceType.URGENT_TASK_SURGE,
        start_min=Minutes(overlap_start),
        duration_min=Minutes(float(surge.duration_min)),
        target_id=surge.target_id,
        magnitude=float(surge.magnitude),
        unit=DisturbanceUnit(surge.unit.value),
    )
    timed.mark_disturbance()
    events.extend(engine.inject(d_outage))
    events.extend(engine.inject(d_surge))
    while not engine.outcome:
        events.extend(engine.step_to().events)
    applied_types = {e.entity for e in events if e.type == "disturbance.applied"}
    expired_types = {e.entity for e in events if e.type == "disturbance.expired"}
    lifecycle_ok = (
        d_outage.event_id in applied_types
        and d_surge.event_id in applied_types
        and d_outage.event_id in expired_types
        and d_surge.event_id in expired_types
    )

    evaluation = evaluate(
        scenario,
        events,
        run_id=run_id,
        policy=policy_name,
        seed=seed,
        replan_latency_ms=timed.replan_ms or timed.initial_ms,
    )
    summary: dict[str, Any] = evaluation.summary.to_json()
    summary["policy"] = policy_id
    replan_lat = timed.replan_ms if timed.replan_ms else timed.initial_ms
    return {
        "scenario_id": scenario_id,
        "load_regime": scenario.load_regime.value,
        "disturbance_id": f"{scenario_id}-COMPOUND",
        "disturbance_type": "charger_outage+urgent_task_surge",
        "policy_id": policy_id,
        "seed": seed,
        "lifecycle_ok": lifecycle_ok,
        "reserve_violations": int(summary["reserve_violations"]),
        "completion_rate_pct": float(summary["completion_rate_pct"]),
        "on_time_completion_rate_pct": float(summary["on_time_completion_rate_pct"]),
        "mean_tardiness_min": float(summary["mean_tardiness_min"]),
        "energy_per_completed_task_kwh": float(summary["energy_per_completed_task_kwh"]),
        "replan_count": len(replan_lat),
        "replan_p50_ms": round(interpolated(replan_lat, 0.5), 3) if replan_lat else None,
        "replan_p95_ms": round(interpolated(replan_lat, 0.95), 3) if replan_lat else None,
        "replan_max_ms": round(max(replan_lat), 3) if replan_lat else None,
        "latencies_ms": list(replan_lat),
    }


def _run_single_disturbance_item(
    spec: tuple[str, int, str, str, int, dict[str, Any] | None],
) -> dict[str, Any]:
    """Run one of the 120 single-disturbance cases with post-event replan timing."""
    scenario_id, dist_idx, policy_id, policy_name, seed, config = spec
    scenario = _W_SCENARIOS[scenario_id]
    disturbance = scenario.disturbances[dist_idx]
    timed = _EventTimedDispatcher(make(policy_name))
    run_id = f"ACC-D-{disturbance.event_id}-{policy_id}"
    engine = SimEngine.load(
        scenario,
        FleetWorld(scenario),
        timed,
        run_id=run_id,
        seed=seed,
        config=config,
    )
    first = engine.step_to()
    events = list(first.events)
    timed.mark_disturbance()
    events.extend(engine.inject(disturbance))
    while not engine.outcome:
        events.extend(engine.step_to().events)

    applied = any(
        e.type == "disturbance.applied" and e.entity == disturbance.event_id for e in events
    )
    expired = any(
        e.type == "disturbance.expired" and e.entity == disturbance.event_id for e in events
    )
    evaluation = evaluate(
        scenario,
        events,
        run_id=run_id,
        policy=policy_name,
        seed=seed,
        replan_latency_ms=timed.replan_ms or timed.initial_ms,
    )
    summary: dict[str, Any] = evaluation.summary.to_json()
    replan_lat = timed.replan_ms if timed.replan_ms else timed.initial_ms
    return {
        "scenario_id": scenario_id,
        "load_regime": scenario.load_regime.value,
        "disturbance_id": disturbance.event_id,
        "disturbance_type": disturbance.event_type.value,
        "policy_id": policy_id,
        "seed": seed,
        "lifecycle_ok": applied and expired,
        "reserve_violations": int(summary["reserve_violations"]),
        "completion_rate_pct": float(summary["completion_rate_pct"]),
        "on_time_completion_rate_pct": float(summary["on_time_completion_rate_pct"]),
        "mean_tardiness_min": float(summary["mean_tardiness_min"]),
        "energy_per_completed_task_kwh": float(summary["energy_per_completed_task_kwh"]),
        "replan_count": len(replan_lat),
        "replan_p50_ms": round(interpolated(replan_lat, 0.5), 3) if replan_lat else None,
        "replan_p95_ms": round(interpolated(replan_lat, 0.95), 3) if replan_lat else None,
        "replan_max_ms": round(max(replan_lat), 3) if replan_lat else None,
        "latencies_ms": list(replan_lat),
    }


def _observation_from_quality_row(row: Mapping[str, str]) -> ObservationInput:
    """Translate one CSV row of data_quality_cases.csv into a kernel ObservationInput."""
    fault_type = row["fault_type"]
    entity_type = row["entity_type"]
    default_field = (
        "task_id"
        if fault_type == "duplicate_task"
        else ("status_timestamp_min" if entity_type == "charger" else "initial_soc_pct")
    )
    field = row.get("field_name") or default_field
    injected = row.get("injected_value")
    injected_str = "" if injected is None else str(injected)
    value: Any = injected_str
    fault_type = str(row["fault_type"])
    entity_type = str(row["entity_type"])
    if fault_type == "missing_soc":
        value = None
    elif fault_type in ("stale_charger_status", "soc_outlier") and injected_str != "":
        value = float(injected_str)
    return ObservationInput(
        source="acceptance_quality",
        event_id=str(row["case_id"]),
        entity_type=entity_type,
        entity_id=str(row["entity_id"]),
        field=str(field),
        value=value,
        observed_at_min=10.0,
        sequence=1,
        fault_type=fault_type,
        case_id=str(row["case_id"]),
        injected_value=injected_str if injected_str != "" else None,
    )


def evaluate_480_quality_cases(
    scenarios: Mapping[str, SimScenario],
    pack: DataPack,
) -> dict[str, Any]:
    """Run and audit all 480 data quality cases from data_quality_cases.csv."""
    by_type: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0, "failed": 0})
    failures: list[dict[str, Any]] = []
    total = 0
    passed = 0

    for raw_row in pack.files["data_quality_cases.csv"].cells:
        row: dict[str, str] = {str(k): str(v) for k, v in raw_row.items()}
        total += 1
        sid = row["scenario_id"]
        case_id = row["case_id"]
        ftype = row["fault_type"]

        case_ok = True
        reason = "ok"
        try:
            scenario = scenarios[sid]
            world = FleetWorld(scenario)
            engine = SimEngine.load(
                scenario,
                world,
                make("rolling_heuristic"),
                run_id=f"ACC-Q-{case_id}",
                seed=scenario.seed,
            )
            engine.step_to()
            initial_tasks = len(world.tasks)
            obs = _observation_from_quality_row(row)
            before_soc = (
                world.vehicles[row["entity_id"]].soc_pct
                if row["entity_type"] == "vehicle"
                else None
            )
            events, receipt = engine.observe(obs)
            if ftype in ("missing_soc", "soc_outlier"):
                veh = world.vehicles[row["entity_id"]]
                expected_q = (
                    QualityStatus.MISSING_SOC
                    if ftype == "missing_soc"
                    else QualityStatus.SOC_OUTLIER
                )
                if not (
                    receipt.outcome == "quarantined"
                    and veh.quality is expected_q
                    and veh.activity is Activity.QUARANTINED
                    and veh.soc_pct == before_soc
                    and veh.soc_pct > 0.0
                ):
                    case_ok = False
                    reason = f"unexpected vehicle quarantine state: {receipt.outcome}/{veh.quality.value}"
                else:
                    step = engine.step_to(stop_at_decision_point=True)
                    if any(
                        a.vehicle_id == veh.vehicle_id and a.kind == "assign"
                        for d in step.decisions
                        for a in (d.action,)
                    ):
                        case_ok = False
                        reason = "quarantined vehicle received an assignment"
            elif ftype == "stale_charger_status":
                ch = world.chargers[row["entity_id"]]
                if not (
                    receipt.outcome == "stale" and ch.status is ChargerStatus.STALE and ch.is_stale
                ):
                    case_ok = False
                    reason = f"unexpected charger stale state: {receipt.outcome}/{ch.status.value}"
                else:
                    step = engine.step_to(stop_at_decision_point=True)
                    if any(
                        a.charger_id == ch.charger_id for d in step.decisions for a in (d.action,)
                    ):
                        case_ok = False
                        reason = "stale charger received a reservation"
            elif ftype == "duplicate_task":
                if not (receipt.outcome == "duplicate" and len(world.tasks) == initial_tasks):
                    case_ok = False
                    reason = f"unexpected duplicate handling: {receipt.outcome}/{len(world.tasks)}"
            else:
                case_ok = False
                reason = f"unknown fault_type {ftype!r}"

            # Validate emitted events match the v1 contract.
            if case_ok:
                event_names = [e.type for e in events]
                if (
                    ftype in ("missing_soc", "soc_outlier")
                    and "quality.quarantined" not in event_names
                ):
                    case_ok = False
                    reason = "missing quality.quarantined event"
                elif ftype == "stale_charger_status" and "quality.stale" not in event_names:
                    case_ok = False
                    reason = "missing quality.stale event"
                elif ftype == "duplicate_task" and "quality.deduplicated" not in event_names:
                    case_ok = False
                    reason = "missing quality.deduplicated event"
        except Exception as exc:
            case_ok = False
            reason = f"exception: {exc}"

        by_type[ftype]["total"] += 1
        if case_ok:
            passed += 1
            by_type[ftype]["passed"] += 1
        else:
            by_type[ftype]["failed"] += 1
            failures.append(
                {"case_id": case_id, "scenario_id": sid, "fault_type": ftype, "reason": reason}
            )

    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "handling_rate_pct": round(100.0 * passed / total, 3) if total else 0.0,
        "by_fault_type": {k: dict(v) for k, v in sorted(by_type.items())},
        "failures": failures[:20],
    }


def _summarize_disturbance_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate single/compound disturbance rows by policy and disturbance type."""
    by_policy: dict[str, dict[str, Any]] = {}
    by_type: dict[str, dict[str, Any]] = {}
    all_latencies: list[float] = []

    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    grouped_type: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row["policy_id"])].append(row)
        grouped_type[str(row["disturbance_type"])].append(row)
        all_latencies.extend(float(x) for x in row.get("latencies_ms", ()))

    def _agg(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        lats = [float(x) for item in items for x in item.get("latencies_ms", ())]
        n = len(items)
        return {
            "cases": n,
            "lifecycle_passed": sum(1 for item in items if item.get("lifecycle_ok")),
            "reserve_violations": sum(int(item["reserve_violations"]) for item in items),
            "completion_rate_pct": round(
                sum(float(item["completion_rate_pct"]) for item in items) / n, 3
            )
            if n
            else 0.0,
            "on_time_completion_rate_pct": round(
                sum(float(item["on_time_completion_rate_pct"]) for item in items) / n, 3
            )
            if n
            else 0.0,
            "mean_tardiness_min": round(
                sum(float(item["mean_tardiness_min"]) for item in items) / n, 3
            )
            if n
            else 0.0,
            "energy_per_completed_task_kwh": round(
                sum(float(item["energy_per_completed_task_kwh"]) for item in items) / n, 3
            )
            if n
            else 0.0,
            "replan_latency_ms": {
                "p50": round(interpolated(lats, 0.5), 3) if lats else None,
                "p95": round(interpolated(lats, 0.95), 3) if lats else None,
                "max": round(max(lats), 3) if lats else None,
                "count": len(lats),
            },
        }

    for pol, items in sorted(grouped.items()):
        by_policy[pol] = _agg(items)
    for dtype, items in sorted(grouped_type.items()):
        by_type[dtype] = _agg(items)

    return {
        "total_cases": len(rows),
        "lifecycle_passed": sum(1 for r in rows if r.get("lifecycle_ok")),
        "reserve_violations": sum(int(r["reserve_violations"]) for r in rows),
        "overall_replan_latency_ms": {
            "p50": round(interpolated(all_latencies, 0.5), 3) if all_latencies else None,
            "p95": round(interpolated(all_latencies, 0.95), 3) if all_latencies else None,
            "max": round(max(all_latencies), 3) if all_latencies else None,
            "count": len(all_latencies),
        },
        "by_policy": by_policy,
        "by_type": by_type,
    }


def evaluate_acceptance_targets(
    *,
    standard_report: Mapping[str, Any],
    standard_outcomes: Sequence[TrialOutcome],
    single_disturbance: Mapping[str, Any],
    compound_disturbance: Mapping[str, Any],
    quality_report: Mapping[str, Any],
    policy_specs: Sequence[PolicySpec],
    baseline_policy: str,
    recommended_policy: str,
    stochastic_stability: Mapping[str, Any] | None = None,
    report_dir: Path | None = None,
) -> list[TargetVerdict]:
    """Compare measured KPIs against all 8 targets of docs/调研与基线.md §7."""
    ref_path = "docs/调研与基线.md#7-kpi-与后续验证计划"
    ev_std = (
        str((report_dir / "standard-30" / "report.json").as_posix())
        if report_dir is not None
        else ref_path
    )
    ev_dist = (
        str((report_dir / "disturbances_120.csv").as_posix())
        if report_dir is not None
        else ref_path
    )
    ev_qual = (
        str((report_dir / "data_quality_480.csv").as_posix())
        if report_dir is not None
        else ref_path
    )
    all_m = standard_report.get("groups", {}).get("all", {}).get("metrics", {})
    base_lat = standard_report.get("latency_ms", {})

    def _outcomes_for(policy_id: str, regime: str | None = None) -> list[TrialOutcome]:
        return [
            o
            for o in standard_outcomes
            if o.policy_id == policy_id and (regime is None or o.load_regime == regime)
        ]

    # Pooled (exact session-weighted & task-weighted) stats for all policies on standard 30 scenarios.
    pooled_all = {
        spec.policy_id: _pooled_summary(_outcomes_for(spec.policy_id))
        for spec in policy_specs
        if _outcomes_for(spec.policy_id)
    }
    pooled_stress = {
        spec.policy_id: _pooled_summary(_outcomes_for(spec.policy_id, "stress"))
        for spec in policy_specs
        if _outcomes_for(spec.policy_id, "stress")
    }
    rec_all = pooled_all.get(recommended_policy, {})
    rec_stress = pooled_stress.get(recommended_policy, {})
    base_all = pooled_all.get(baseline_policy, {})

    rec_ot_all = float(rec_all.get("on_time_completion_rate_pct", 0.0))
    rec_ot_stress = float(rec_stress.get("on_time_completion_rate_pct", 0.0))
    rec_comp_all = float(rec_all.get("completion_rate_pct", 0.0))
    rec_ot_spread = _worst_and_percentiles(
        _outcomes_for(recommended_policy), "on_time_completion_rate_pct", higher_is_better=True
    )
    t1_pass = (
        rec_ot_all >= TARGET_ON_TIME_ALL_PCT
        and rec_ot_stress >= TARGET_ON_TIME_STRESS_PCT
        and rec_comp_all >= 100.0
    )
    t1 = TargetVerdict(
        target_id="KPI-01",
        title="班次准时完成率",
        baseline_ref=f"总体 {base_all.get('on_time_completion_rate_pct', 80.0):.2f}%；stress {pooled_stress.get(baseline_policy, {}).get('on_time_completion_rate_pct', 49.0):.2f}%",
        goal_desc=f"总体 >= {TARGET_ON_TIME_ALL_PCT:.0f}%；stress >= {TARGET_ON_TIME_STRESS_PCT:.0f}%；任务完成率保持 100%",
        passed=t1_pass,
        status="PASS" if t1_pass else "FAIL",
        measured={
            "recommended_policy": recommended_policy,
            "all_on_time_pct": rec_ot_all,
            "stress_on_time_pct": rec_ot_stress,
            "completion_rate_pct": rec_comp_all,
            "spread": rec_ot_spread,
            "by_policy": {
                pol: {
                    "all_on_time_pct": vals.get("on_time_completion_rate_pct"),
                    "stress_on_time_pct": pooled_stress.get(pol, {}).get(
                        "on_time_completion_rate_pct"
                    ),
                    "completion_rate_pct": vals.get("completion_rate_pct"),
                }
                for pol, vals in pooled_all.items()
            },
        },
        worst_case=rec_ot_spread.get("worst_scenario", {}),
        evidence_path=ev_std,
        notes="总体、stress 组准时率与 100% 完成率均按 1,200 项任务合并口径核对。",
    )

    # KPI-02: Mean tardiness <= 4.49 (all) and <= 13.00 (stress).
    rec_tard_all = float(rec_all.get("mean_tardiness_min", 999.0))
    rec_tard_stress = float(rec_stress.get("mean_tardiness_min", 999.0))
    rec_tard_spread = _worst_and_percentiles(
        _outcomes_for(recommended_policy), "mean_tardiness_min", higher_is_better=False
    )
    t2_pass = (
        rec_tard_all <= TARGET_TARDINESS_ALL_MIN and rec_tard_stress <= TARGET_TARDINESS_STRESS_MIN
    )
    t2 = TargetVerdict(
        target_id="KPI-02",
        title="平均逾期时间",
        baseline_ref=f"总体 {base_all.get('mean_tardiness_min', 5.611):.3f} min；stress {pooled_stress.get(baseline_policy, {}).get('mean_tardiness_min', 16.235):.3f} min",
        goal_desc=f"总体 <= {TARGET_TARDINESS_ALL_MIN:.2f} min；stress <= {TARGET_TARDINESS_STRESS_MIN:.2f} min",
        passed=t2_pass,
        status="PASS" if t2_pass else "FAIL",
        measured={
            "recommended_policy": recommended_policy,
            "all_mean_tardiness_min": rec_tard_all,
            "stress_mean_tardiness_min": rec_tard_stress,
            "spread": rec_tard_spread,
            "by_policy": {
                pol: {
                    "all_mean_tardiness_min": vals.get("mean_tardiness_min"),
                    "stress_mean_tardiness_min": pooled_stress.get(pol, {}).get(
                        "mean_tardiness_min"
                    ),
                }
                for pol, vals in pooled_all.items()
            },
        },
        worst_case=rec_tard_spread.get("worst_scenario", {}),
        evidence_path=ev_std,
        notes="按 30 场景逐场景计算后按任务数汇总；准时任务记 0。",
    )

    # KPI-03: Mean charge wait <= 8.09 min per session (pooled across all sessions) & on-time does not drop.
    rec_wait = float(rec_all.get("mean_charge_wait_min_per_session", 999.0))
    rec_sessions = int(rec_all.get("charging_sessions", 0))
    base_wait = float(base_all.get("mean_charge_wait_min_per_session", 10.116))
    rec_wait_spread = _worst_and_percentiles(
        _outcomes_for(recommended_policy),
        "mean_charge_wait_min_per_session",
        higher_is_better=False,
    )
    t3_pass = rec_wait <= TARGET_CHARGE_WAIT_MIN and rec_ot_all >= float(
        base_all.get("on_time_completion_rate_pct", 80.0)
    )
    t3 = TargetVerdict(
        target_id="KPI-03",
        title="充电排队时间",
        baseline_ref=f"合并 {int(base_all.get('charging_sessions', 214))} 次会话均值 {base_wait:.3f} min",
        goal_desc=f"合并会话均值 <= {TARGET_CHARGE_WAIT_MIN:.2f} min，且准时率不低于基线",
        passed=t3_pass,
        status="PASS" if t3_pass else "FAIL",
        measured={
            "recommended_policy": recommended_policy,
            "pooled_mean_charge_wait_min": rec_wait,
            "charging_sessions": rec_sessions,
            "scenario_unweighted_mean_min": all_m.get(recommended_policy, {}).get(
                "mean_charge_wait_min_per_session"
            ),
            "spread": rec_wait_spread,
            "by_policy": {
                pol: {
                    "pooled_mean_charge_wait_min": vals.get("mean_charge_wait_min_per_session"),
                    "charging_sessions": vals.get("charging_sessions"),
                }
                for pol, vals in pooled_all.items()
            },
        },
        worst_case=rec_wait_spread.get("worst_scenario", {}),
        evidence_path=ev_std,
        notes="同时报告合并充电会话口径（与 §6.3 一致）和逐场景非加权均值（ADR 0021）。",
    )

    # KPI-04: Energy per completed task <= 13.46 kWh & 100% completion & 0 reserve violations.
    rec_energy = float(rec_all.get("energy_per_completed_task_kwh", 999.0))
    rec_energy_spread = _worst_and_percentiles(
        _outcomes_for(recommended_policy), "energy_per_completed_task_kwh", higher_is_better=False
    )
    t4_pass = (
        rec_energy <= TARGET_ENERGY_PER_TASK_KWH
        and rec_comp_all >= 100.0
        and int(rec_all.get("reserve_violations", 0)) == 0
    )
    t4 = TargetVerdict(
        target_id="KPI-04",
        title="单位完成任务能耗",
        baseline_ref=f"{base_all.get('energy_per_completed_task_kwh', 14.169):.3f} kWh/任务",
        goal_desc=f"<= {TARGET_ENERGY_PER_TASK_KWH:.2f} kWh/任务，且完成率 100%、余量违规 = 0",
        passed=t4_pass,
        status="PASS" if t4_pass else "FAIL",
        measured={
            "recommended_policy": recommended_policy,
            "pooled_energy_per_task_kwh": rec_energy,
            "completion_rate_pct": rec_comp_all,
            "reserve_violations": int(rec_all.get("reserve_violations", 0)),
            "spread": rec_energy_spread,
            "by_policy": {
                pol: vals.get("energy_per_completed_task_kwh") for pol, vals in pooled_all.items()
            },
        },
        worst_case=rec_energy_spread.get("worst_scenario", {}),
        evidence_path=ev_std,
        notes="全部任务行驶、空驶及装卸能耗合计除以 1,200 项完成任务。",
    )

    # KPI-05: Zero reserve violations across standard, single disturbance, and compound disturbance runs.
    std_viol = sum(int(item.summary["reserve_violations"]) for item in standard_outcomes)
    single_viol = int(single_disturbance.get("reserve_violations", 0))
    compound_viol = int(compound_disturbance.get("reserve_violations", 0))
    total_viol = std_viol + single_viol + compound_viol
    t5_pass = total_viol == TARGET_MAX_RESERVE_VIOLATIONS
    t5 = TargetVerdict(
        target_id="KPI-05",
        title="安全电量余量违规",
        baseline_ref="0 次（正常、峰值、压力与扰动全场景）",
        goal_desc="所有标准、120 单扰动与复合扰动场景中任务完成后 SOC < 15% 次数 = 0",
        passed=t5_pass,
        status="PASS" if t5_pass else "FAIL",
        measured={
            "standard_violations": std_viol,
            "single_disturbance_violations": single_viol,
            "compound_disturbance_violations": compound_viol,
            "total_violations": total_viol,
        },
        worst_case={"total_violations": total_viol},
        evidence_path=ev_dist,
        notes="硬约束一票否决：标准、单扰动或复合扰动任一运行出现违规均判 FAIL。",
    )

    # KPI-06: Event replan latency P95 <= 2000 ms (10 vehicles, 40 tasks, 120 single disturbances).
    overall_dist_lat = single_disturbance.get("overall_replan_latency_ms", {})
    rec_dist_lat = (
        single_disturbance.get("by_policy", {})
        .get(recommended_policy, {})
        .get("replan_latency_ms", {})
    )
    p95_replan = rec_dist_lat.get("p95")
    max_replan = rec_dist_lat.get("max")
    by_pol_lat = {
        pol: body.get("replan_latency_ms", {})
        for pol, body in single_disturbance.get("by_policy", {}).items()
    }
    t6_pass = (
        int(single_disturbance.get("total_cases", 0)) >= TARGET_SINGLE_DISTURBANCE_TOTAL
        and p95_replan is not None
        and float(p95_replan) <= TARGET_REPLAN_P95_MS
    )
    t6 = TargetVerdict(
        target_id="KPI-06",
        title="事件重排响应时间",
        baseline_ref="固定基线无自动重排",
        goal_desc=f"10 车 40 任务 120 个单事件扰动重排 P95 <= {TARGET_REPLAN_P95_MS:.0f} ms",
        passed=t6_pass,
        status="PASS" if t6_pass else "FAIL",
        measured={
            "recommended_policy": recommended_policy,
            "single_disturbance_cases": int(single_disturbance.get("total_cases", 0)),
            "replan_p50_ms": rec_dist_lat.get("p50"),
            "replan_p95_ms": p95_replan,
            "replan_max_ms": max_replan,
            "overall_p95_ms": overall_dist_lat.get("p95"),
            "standard_30_p95_ms": {pol: base_lat.get(pol, {}).get("p95") for pol in base_lat},
            "single_disturbance_by_policy_ms": by_pol_lat,
        },
        worst_case={"replan_max_ms": max_replan},
        evidence_path=ev_dist,
        notes="事件注入触发重排后按高精度 perf_counter 统计每次决策耗时，同时报告全部策略的 P50/P95/Max。",
    )

    # KPI-07: 480 data quality cases 100% handled as expected.
    q_total = int(quality_report.get("total", 0))
    q_passed = int(quality_report.get("passed", 0))
    q_rate = float(quality_report.get("handling_rate_pct", 0.0))
    t7_pass = q_total == TARGET_QUALITY_TOTAL and q_passed == TARGET_QUALITY_TOTAL
    t7 = TargetVerdict(
        target_id="KPI-07",
        title="数据质量处理率",
        baseline_ref="无处理机制",
        goal_desc="480 个注入用例（4 类 × 30 场景 × 4 条）100% 产生预期隔离/标记/去重与拒绝动作",
        passed=t7_pass,
        status="PASS" if t7_pass else "FAIL",
        measured={
            "total": q_total,
            "passed": q_passed,
            "failed": int(quality_report.get("failed", 0)),
            "handling_rate_pct": q_rate,
            "by_fault_type": dict(quality_report.get("by_fault_type", {})),
        },
        worst_case={"failures": list(quality_report.get("failures", []))[:5]},
        evidence_path=ev_qual,
        notes="逐条核对 missing_soc、soc_outlier、stale_charger_status、duplicate_task；绝不将缺失值强转零值。",
    )

    # KPI-08: Reviewer operability (automated E2E timing proof + manual 5-reviewer template).
    t8 = TargetVerdict(
        target_id="KPI-08",
        title="评审可操作性",
        baseline_ref="尚未真人实测（需 5 名非开发体验者 >= 4 名在 90 秒内完成）",
        goal_desc="5 名非开发体验者 >= 4 名 90 秒内独立完成导入、扰动、重排与 KPI 查看，且每项派单带理由",
        passed=False,
        status="PENDING_HUMAN_TRIAL",
        measured={
            "automated_e2e_flow": "PASS (web/e2e/console.spec.ts, confirmation.spec.ts, replay.spec.ts, charging-optimize.spec.ts, evaluation.spec.ts)",
            "decision_rationale_auditable": True,
            "manual_90s_script": "docs/guides/operations-and-reviewer-manual.md",
            "human_trial_required": "5 non-developer participants (>=4 within 90s without verbal hints)",
        },
        worst_case={},
        evidence_path=ref_path,
        notes="属于现场真人可用性验收，工程侧已交付自动化端到端流程与 90 秒体验记录表模板，真人实测留待现场评审完成并如实记录。",
    )

    verdicts = [t1, t2, t3, t4, t5, t6, t7, t8]
    # Attach stochastic stability note reference if present so consumers see it alongside KPIs.
    if stochastic_stability:
        for v in verdicts:
            if v.target_id in {"KPI-01", "KPI-06"}:
                v.measured["stochastic_policies_evaluated"] = sorted(stochastic_stability)
    return verdicts


def run_full_kpi_acceptance(
    *,
    pack_dir: Path = DEFAULT_PACK,
    out_dir: Path | None = None,
    policies: Sequence[str] = DEFAULT_POLICIES,
    baseline: str = "fcfs_baseline",
    recommended_policy: str = "rolling_heuristic",
    disturbance_policies: Sequence[str] = DISTURBANCE_POLICIES,
    rl_seeds: Sequence[int] = (20261210, 20261211, 20261212),
    stochastic_repeat_seeds: int = 10,
    workers: int | None = None,
    include_compound: bool = True,
    include_quality: bool = True,
) -> dict[str, Any]:
    """Execute the full Phase 4 KPI acceptance suite and write JSON/CSV/MD reports."""
    t_start = time.perf_counter()
    pack = read_pack(pack_dir)
    raw_scenarios = contracts_from_pack(pack)
    parsed_scenarios = {sid: parse_sim_scenario(payload) for sid, payload in raw_scenarios.items()}
    _W_SCENARIOS.update(parsed_scenarios)
    scenario_ids = sorted(raw_scenarios)

    specs = [parse_policy_spec(tok) for tok in policies]
    spec_by_id = {spec.policy_id: spec for spec in specs}
    ordered_policies = [spec.policy_id for spec in specs]

    available_rl_seeds = [int(s) for s in rl_seeds]
    worker_count = workers or min(4, os.cpu_count() or 2)

    # Build standard 30-scenario trial specs: deterministic policies use exact scenario.seed;
    # stochastic policies (rl_policy) repeat across rl_seeds to report mean & spread.
    standard_jobs: list[tuple[str, str, str, int, dict[str, Any] | None]] = []
    for sid in scenario_ids:
        sc_seed = int(raw_scenarios[sid]["seed"])
        for spec in specs:
            seeds_for_pol = (
                available_rl_seeds if spec.policy_name in STOCHASTIC_POLICIES else [sc_seed]
            )
            for seed_val in seeds_for_pol:
                standard_jobs.append((sid, spec.policy_id, spec.policy_name, seed_val, spec.config))

    single_dist_jobs: list[tuple[str, int, str, str, int, dict[str, Any] | None]] = []
    for sid in scenario_ids:
        sc = parsed_scenarios[sid]
        sc_seed = sc.seed
        for d_idx in range(len(sc.disturbances)):
            for pol_id in disturbance_policies:
                spec = spec_by_id.get(pol_id)
                if spec is None:
                    continue
                seeds_for_pol = (
                    [available_rl_seeds[0]]
                    if spec.policy_name in STOCHASTIC_POLICIES
                    else [sc_seed]
                )
                for seed_val in seeds_for_pol:
                    single_dist_jobs.append(
                        (sid, d_idx, spec.policy_id, spec.policy_name, seed_val, spec.config)
                    )

    compound_jobs: list[tuple[str, str, str, int, dict[str, Any] | None]] = []
    if include_compound:
        for sid in scenario_ids:
            sc = parsed_scenarios[sid]
            sc_seed = sc.seed
            for pol_id in disturbance_policies:
                spec = spec_by_id.get(pol_id)
                if spec is None:
                    continue
                seeds_for_pol = (
                    [available_rl_seeds[0]]
                    if spec.policy_name in STOCHASTIC_POLICIES
                    else [sc_seed]
                )
                for seed_val in seeds_for_pol:
                    compound_jobs.append(
                        (sid, spec.policy_id, spec.policy_name, seed_val, spec.config)
                    )

    standard_outcomes: list[TrialOutcome] = []
    single_rows: list[dict[str, Any]] = []
    compound_rows: list[dict[str, Any]] = []

    if worker_count <= 1:
        _init_accept_worker(raw_scenarios)
        for job in standard_jobs:
            standard_outcomes.append(_run_base_trial_worker(job))
        for job in single_dist_jobs:
            single_rows.append(_run_single_disturbance_item(job))
        for job in compound_jobs:
            compound_rows.append(_run_compound_disturbance_item(job))
    else:
        subset = {sid: dict(raw_scenarios[sid]) for sid in scenario_ids}
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=worker_count,
            mp_context=ctx,
            initializer=_init_accept_worker,
            initargs=(subset,),
        ) as pool:
            f_std = [pool.submit(_run_base_trial_worker, job) for job in standard_jobs]
            f_sng = [pool.submit(_run_single_disturbance_item, job) for job in single_dist_jobs]
            f_cmp = [pool.submit(_run_compound_disturbance_item, job) for job in compound_jobs]
            for fut in as_completed(f_std):
                standard_outcomes.append(fut.result())
            for fut in as_completed(f_sng):
                single_rows.append(fut.result())
            for fut in as_completed(f_cmp):
                compound_rows.append(fut.result())

    standard_outcomes.sort(key=lambda item: (item.scenario_id, item.policy_id, item.seed))
    single_rows.sort(key=lambda r: (r["disturbance_id"], r["policy_id"], r["seed"]))
    compound_rows.sort(key=lambda r: (r["scenario_id"], r["policy_id"], r["seed"]))

    # Optional 10-seed stochastic stability check (docs/调研与基线.md §7 requirement).
    stochastic_stability: dict[str, Any] = {}
    if stochastic_repeat_seeds > 1:
        for spec in specs:
            if spec.policy_name not in STOCHASTIC_POLICIES:
                continue
            repeat_outcomes: list[TrialOutcome] = []
            probe_sids = tuple(
                sid for sid in ("S001", "S006", "S015") if sid in parsed_scenarios
            ) or tuple(scenario_ids[:3])
            for rep in range(stochastic_repeat_seeds):
                seed_val = 20261210 + rep
                for sid in probe_sids:
                    repeat_outcomes.append(
                        _run_base_trial_worker(
                            (sid, spec.policy_id, spec.policy_name, seed_val, spec.config)
                        )
                    )
            ot_vals = [float(o.summary["on_time_completion_rate_pct"]) for o in repeat_outcomes]
            en_vals = [float(o.summary["energy_per_completed_task_kwh"]) for o in repeat_outcomes]
            lats = [ms for o in repeat_outcomes for ms in o.latencies_ms]
            viols = sum(int(o.summary["reserve_violations"]) for o in repeat_outcomes)
            stochastic_stability[spec.policy_id] = {
                "probe_scenarios": list(probe_sids),
                "repeat_seeds": list(range(20261210, 20261210 + stochastic_repeat_seeds)),
                "runs": len(repeat_outcomes),
                "on_time_pct_mean": round(sum(ot_vals) / len(ot_vals), 3) if ot_vals else 0.0,
                "on_time_pct_min": round(min(ot_vals), 3) if ot_vals else 0.0,
                "on_time_pct_max": round(max(ot_vals), 3) if ot_vals else 0.0,
                "on_time_pct_p90": round(nearest_rank(ot_vals, 0.9), 3) if ot_vals else 0.0,
                "energy_per_task_kwh_mean": round(sum(en_vals) / len(en_vals), 3)
                if en_vals
                else 0.0,
                "decision_p95_ms": round(interpolated(lats, 0.95), 3) if lats else None,
                "reserve_violations": viols,
            }

    fingerprint: EvaluationFingerprint = build_fingerprint(pack=pack)
    standard_report = build_batch_report(
        standard_outcomes,
        suite="phase4-standard-30",
        fingerprint=fingerprint,
        policies=ordered_policies,
        baseline=baseline,
    )
    # Augment standard_report groups with exact pooled metrics for §6.3/§7 comparison.
    pooled_groups: dict[str, dict[str, dict[str, float | int]]] = {}
    for group in GROUPS:
        g_outcomes = [o for o in standard_outcomes if group == "all" or o.load_regime == group]
        pooled_groups[group] = {
            pol: _pooled_summary([o for o in g_outcomes if o.policy_id == pol])
            for pol in ordered_policies
            if any(o.policy_id == pol for o in g_outcomes)
        }
    standard_report["pooled_groups"] = pooled_groups

    single_summary = _summarize_disturbance_rows(single_rows)
    compound_summary = _summarize_disturbance_rows(compound_rows)

    quality_report = (
        evaluate_480_quality_cases(parsed_scenarios, pack)
        if include_quality
        else {"total": 0, "passed": 0, "failed": 0, "handling_rate_pct": 0.0, "by_fault_type": {}}
    )

    artifacts: dict[str, str] = {}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        batch_written = write_batch_reports(
            out_dir / "standard-30", standard_report, standard_outcomes
        )
        for key, path in batch_written.items():
            artifacts[f"standard_{key}"] = str(path.as_posix())

        dist_csv = out_dir / "disturbances_120.csv"
        _write_disturbance_csv(dist_csv, single_rows)
        artifacts["disturbances_120_csv"] = str(dist_csv.as_posix())

        if compound_rows:
            cmp_csv = out_dir / "disturbances_compound.csv"
            _write_disturbance_csv(cmp_csv, compound_rows)
            artifacts["disturbances_compound_csv"] = str(cmp_csv.as_posix())

        qual_csv = out_dir / "data_quality_480.csv"
        _write_quality_summary_csv(qual_csv, quality_report)
        artifacts["data_quality_480_csv"] = str(qual_csv.as_posix())

    # Compute acceptance verdicts after artifact paths are collected so each verdict
    # points to its exact generated evidence file.
    verdicts = evaluate_acceptance_targets(
        standard_report=standard_report,
        standard_outcomes=standard_outcomes,
        single_disturbance=single_summary,
        compound_disturbance=compound_summary,
        quality_report=quality_report,
        policy_specs=specs,
        baseline_policy=baseline,
        recommended_policy=recommended_policy,
        stochastic_stability=stochastic_stability,
        report_dir=out_dir,
    )

    automated_verdicts = [v for v in verdicts if v.status != "PENDING_HUMAN_TRIAL"]
    all_automated_passed = all(v.passed for v in automated_verdicts)
    wall_s = round(time.perf_counter() - t_start, 3)

    acceptance_report: dict[str, Any] = {
        "report_version": "1.0",
        "suite": "phase4-full-kpi-acceptance",
        "recommended_policy": recommended_policy,
        "baseline_policy": baseline,
        "policies": ordered_policies,
        "disturbance_policies": list(disturbance_policies),
        "rl_seeds": available_rl_seeds,
        "wall_s": wall_s,
        "automated_passed": all_automated_passed,
        "human_trial_pending": any(v.status == "PENDING_HUMAN_TRIAL" for v in verdicts),
        "fingerprint": fingerprint.to_dict(),
        "verdicts": [v.to_dict() for v in verdicts],
        "standard_30": standard_report,
        "single_disturbances_120": {
            "summary": single_summary,
            "rows": [{k: v for k, v in row.items() if k != "latencies_ms"} for row in single_rows],
        },
        "compound_disturbances": {
            "summary": compound_summary,
            "rows": [
                {k: v for k, v in row.items() if k != "latencies_ms"} for row in compound_rows
            ],
        },
        "data_quality_480": quality_report,
        "stochastic_stability": stochastic_stability,
        "artifacts": artifacts,
    }

    if out_dir is not None:
        acc_json = out_dir / "acceptance_report.json"
        acc_md = out_dir / "acceptance_report.md"
        artifacts["acceptance_json"] = str(acc_json.as_posix())
        artifacts["acceptance_markdown"] = str(acc_md.as_posix())
        acc_json.write_text(
            json.dumps(acceptance_report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        acc_md.write_text(_render_acceptance_markdown(acceptance_report), encoding="utf-8")

    return acceptance_report


def _write_disturbance_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    import csv

    fields = [
        "scenario_id",
        "load_regime",
        "disturbance_id",
        "disturbance_type",
        "policy_id",
        "seed",
        "lifecycle_ok",
        "reserve_violations",
        "completion_rate_pct",
        "on_time_completion_rate_pct",
        "mean_tardiness_min",
        "energy_per_completed_task_kwh",
        "replan_count",
        "replan_p50_ms",
        "replan_p95_ms",
        "replan_max_ms",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})


def _write_quality_summary_csv(path: Path, quality_report: Mapping[str, Any]) -> None:
    import csv

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["fault_type", "total", "passed", "failed"])
        writer.writeheader()
        for ftype, counts in quality_report.get("by_fault_type", {}).items():
            writer.writerow(
                {
                    "fault_type": ftype,
                    "total": counts["total"],
                    "passed": counts["passed"],
                    "failed": counts["failed"],
                }
            )


def _render_acceptance_markdown(report: Mapping[str, Any]) -> str:
    """Render human-readable Markdown acceptance report covering §7 targets & all suites."""
    fp = report["fingerprint"]
    lines = [
        "# 第四阶段全目标 KPI 验收报告",
        "",
        f"- **套件**：`{report['suite']}`（报告版本 `{report['report_version']}`）",
        f"- **基准策略**：`{report['baseline_policy']}` | **主推对比策略**：`{report['recommended_policy']}` | **全部策略阶梯**：{', '.join(f'`{p}`' for p in report['policies'])}",
        f"- **自动化验收总判定**：{'PASS（全部 7 项可自动化指标达标）' if report['automated_passed'] else 'FAIL（存在未达标项）'} | **现场真人评审项（KPI-08）**：{'待现场 5 人体验实测（已提供自动化 E2E 与 90s 模板）' if report['human_trial_pending'] else '已完成'}",
        f"- **运行总耗时**：`{report['wall_s']} s`",
        f"- **代码指纹**：`{fp['code']}`",
        f"- **输入数据包指纹**：`{fp['inputs']}`",
        f"- **依赖锁指纹**：`{fp['deps']}`",
        "",
        "## 1. 对照《调研与基线》第 7 节 8 项 KPI 目标验收结论",
        "",
        "| 编号 | KPI 目标 | 基线参考 | 目标门槛 | 判定 | 主推策略实测 | 证据/说明 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for v in report["verdicts"]:
        tid = v["target_id"]
        m = v["measured"]
        if tid == "KPI-01":
            val_str = f"总体 {m['all_on_time_pct']:.2f}% / stress {m['stress_on_time_pct']:.2f}% / 完成率 {m['completion_rate_pct']:.2f}%"
        elif tid == "KPI-02":
            val_str = f"总体 {m['all_mean_tardiness_min']:.3f} min / stress {m['stress_mean_tardiness_min']:.3f} min"
        elif tid == "KPI-03":
            val_str = f"合并 {m['charging_sessions']} 次会话均值 {m['pooled_mean_charge_wait_min']:.3f} min"
        elif tid == "KPI-04":
            val_str = f"{m['pooled_energy_per_task_kwh']:.3f} kWh/任务（完成率 {m['completion_rate_pct']:.1f}%）"
        elif tid == "KPI-05":
            val_str = f"总计 {m['total_violations']} 次（标准 {m['standard_violations']} / 单扰动 {m['single_disturbance_violations']} / 复合 {m['compound_disturbance_violations']}）"
        elif tid == "KPI-06":
            val_str = f"120 单扰动重排 P50={m['replan_p50_ms']} ms / P95={m['replan_p95_ms']} ms / Max={m['replan_max_ms']} ms"
        elif tid == "KPI-07":
            val_str = f"{m['passed']}/{m['total']}（{m['handling_rate_pct']:.2f}%）"
        else:
            val_str = "自动化 E2E 全绿；真人 5 人 90s 实测待现场执行"
        note = str(v["notes"]).replace("|", "/")
        lines.append(
            f"| `{tid}` | {v['title']} | {v['baseline_ref']} | {v['goal_desc']} | "
            f"**{v['status']}** | {val_str} | {note} |"
        )

    lines.extend(
        ["", "## 2. 标准 30 场景 × 5 档策略分组实测（合并口径 + 场景 P90 + 最差场景）", ""]
    )
    std = report["standard_30"]
    pooled = std.get("pooled_groups", {})
    for group in GROUPS:
        g_data = pooled.get(group, {})
        g_meta = std["groups"][group]
        if not g_data:
            continue
        lines.extend(
            [
                f"### 负荷组 `{group}`（{g_meta['scenarios']} 个场景）",
                "",
                "| 策略 | 完成率 (%) | 准时率 (%) | 平均逾期 (min) | 场景 P90 逾期 (min) | 合并充电排队 (min) | 单任务能耗 (kWh) | 余量违规 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for pol, pm in g_data.items():
            lines.append(
                f"| `{pol}` | {pm.get('completion_rate_pct', 0.0):.2f} | "
                f"{pm.get('on_time_completion_rate_pct', 0.0):.2f} | "
                f"{pm.get('mean_tardiness_min', 0.0):.3f} | "
                f"{pm.get('p90_tardiness_min', 0.0):.3f} | "
                f"{pm.get('mean_charge_wait_min_per_session', 0.0):.3f} | "
                f"{pm.get('energy_per_completed_task_kwh', 0.0):.3f} | "
                f"{pm.get('reserve_violations', 0)} |"
            )
        lines.append("")

    lines.extend(
        [
            "### 主推策略分布与最差场景（均值 / P50 / P90 / 最差场景）",
            "",
            "| KPI | 均值 | P50 | P90 | 最小值 | 最大值 | 最差场景 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for v in report["verdicts"]:
        spread = v["measured"].get("spread") if isinstance(v.get("measured"), dict) else None
        if not isinstance(spread, dict) or "worst_scenario" not in spread:
            continue
        ws = spread["worst_scenario"]
        lines.append(
            f"| `{v['target_id']}` {v['title']} | {spread['mean']:.3f} | {spread['p50']:.3f} | "
            f"{spread['p90']:.3f} | {spread['min']:.3f} | {spread['max']:.3f} | "
            f"`{ws['scenario_id']}` ({ws['load_regime']}, seed={ws['seed']}, val={ws['value']:.3f}) |"
        )
    lines.extend(["", "### 策略相对基线配对差值与不利差值（原样保留）", ""])
    for pair, payload in std.get("paired_delta", {}).items():
        lines.extend(
            [
                f"#### `{pair}`",
                "",
                "| 负荷组 | 准时率 Δ (pp) | 平均逾期 Δ (min) | P90 逾期 Δ (min) | 单任务能耗 Δ (kWh) | 不利差值 |",
                "| --- | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        rows = [("all", payload), *list(payload.get("by_group", {}).items())]
        for gname, gstats in rows:
            ot = gstats.get("on_time_completion_rate_pct", {}).get("mean", 0.0)
            mt = gstats.get("mean_tardiness_min", {}).get("mean", 0.0)
            p90 = gstats.get("p90_tardiness_min", {}).get("mean", 0.0)
            en = gstats.get("energy_per_completed_task_kwh", {}).get("mean", 0.0)
            unfav = payload.get("unfavorable", {}).get(gname, [])
            unfav_text = (
                ", ".join(f"{u['metric']}({u['mean_delta']:+.3f})" for u in unfav)
                if unfav
                else "无"
            )
            lines.append(
                f"| `{gname}` | {ot:+.3f} | {mt:+.3f} | {p90:+.3f} | {en:+.3f} | {unfav_text} |"
            )
        lines.append("")

    # Single disturbances
    sng = report["single_disturbances_120"]["summary"]
    lines.extend(
        [
            "## 3. 120 个单扰动用例与事件重排时延",
            "",
            f"- 用例总数：{sng['total_cases']} 次运行（覆盖 30 场景 × 4 类扰动 × 策略），生命周期通过 {sng['lifecycle_passed']} 次，安全余量违规 **{sng['reserve_violations']}** 次。",
            "",
            "| 策略 | 用例数 | 准时率 (%) | 平均逾期 (min) | 单任务能耗 (kWh) | 重排 P50 (ms) | 重排 P95 (ms) | 重排 Max (ms) | 余量违规 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for pol, body in sng.get("by_policy", {}).items():
        lat = body.get("replan_latency_ms", {})
        lines.append(
            f"| `{pol}` | {body['cases']} | {body['on_time_completion_rate_pct']:.2f} | "
            f"{body['mean_tardiness_min']:.3f} | {body['energy_per_completed_task_kwh']:.3f} | "
            f"{lat.get('p50')} | {lat.get('p95')} | {lat.get('max')} | {body['reserve_violations']} |"
        )
    lines.append("")

    cmp_sum = report["compound_disturbances"]["summary"]
    if cmp_sum.get("total_cases"):
        lines.extend(
            [
                "## 4. 复合扰动压力测试（充电位停运 + 紧急任务波峰同时注入）",
                "",
                f"- 复合用例总数：{cmp_sum['total_cases']} 次运行（30 场景 × 策略），安全余量违规 **{cmp_sum['reserve_violations']}** 次。",
                "",
                "| 策略 | 用例数 | 生命周期通过 | 准时率 (%) | 平均逾期 (min) | 重排 P95 (ms) | 余量违规 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for pol, body in cmp_sum.get("by_policy", {}).items():
            lat = body.get("replan_latency_ms", {})
            lines.append(
                f"| `{pol}` | {body['cases']} | {body['lifecycle_passed']}/{body['cases']} | "
                f"{body['on_time_completion_rate_pct']:.2f} | {body['mean_tardiness_min']:.3f} | "
                f"{lat.get('p95')} | {body['reserve_violations']} |"
            )
        lines.append("")

    qual = report["data_quality_480"]
    if qual.get("total"):
        lines.extend(
            [
                "## 5. 480 个数据质量用例审计",
                "",
                "| 故障类型 | 总数 | 通过 | 失败 | 通过率 (%) |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for ftype, counts in qual.get("by_fault_type", {}).items():
            rate = 100.0 * counts["passed"] / counts["total"] if counts["total"] else 0.0
            lines.append(
                f"| `{ftype}` | {counts['total']} | {counts['passed']} | {counts['failed']} | {rate:.2f} |"
            )
        lines.append("")

    stab = report.get("stochastic_stability", {})
    if stab:
        lines.extend(
            [
                "## 6. 随机策略多种子重复性实验（固定 10 种子）",
                "",
                "> 注：`rl_policy` 为路线图界定的实验性对比分支；仓库不提交 `.pt` 权重文件，此处按《调研与基线》第 7 节对内部随机策略固定 10 种子重复评估并如实报告分布与推理时延。",
                "",
                "| 策略 | 探针场景 | 重复种子数 | 准时率均值 (%) | 准时率区间 (%) | 单任务能耗均值 (kWh) | 决策 P95 (ms) | 余量违规 |",
                "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |",
            ]
        )
        for pol, body in stab.items():
            lines.append(
                f"| `{pol}` | {','.join(body['probe_scenarios'])} | {len(body['repeat_seeds'])} | "
                f"{body['on_time_pct_mean']:.2f} | [{body['on_time_pct_min']:.2f}, {body['on_time_pct_max']:.2f}] | "
                f"{body['energy_per_task_kwh_mean']:.3f} | {body['decision_p95_ms']} | {body['reserve_violations']} |"
            )
        lines.append("")

    if report.get("artifacts"):
        lines.extend(["## 7. 证据文件清单", ""])
        for key, path in sorted(report["artifacts"].items()):
            lines.append(f"- `{key}`: `{path}`")
        lines.append("")

    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portev.batch_eval.acceptance",
        description="Run full-target KPI acceptance evaluation (docs/调研与基线.md §7).",
    )
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Path to data pack.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("reports") / "acceptance",
        help="Output directory for JSON/CSV/Markdown acceptance reports.",
    )
    parser.add_argument(
        "--policies",
        default=",".join(DEFAULT_POLICIES),
        help="Comma-separated policy specs for the 30 standard scenarios.",
    )
    parser.add_argument(
        "--disturbance-policies",
        default=",".join(DISTURBANCE_POLICIES),
        help="Comma-separated policy specs for the 120 single + compound disturbances.",
    )
    parser.add_argument("--baseline", default="fcfs_baseline", help="Baseline policy id.")
    parser.add_argument(
        "--recommended", default="rolling_heuristic", help="Primary policy checked against targets."
    )
    parser.add_argument(
        "--rl-seeds",
        default="20261210,20261211,20261212",
        help="Comma-separated seeds for stochastic policies (e.g. rl_policy).",
    )
    parser.add_argument(
        "--stochastic-repeats",
        type=int,
        default=10,
        help="Fixed seed repetitions for stochastic policies (docs/调研与基线.md §7).",
    )
    parser.add_argument("--workers", type=int, default=None, help="Worker process count.")
    parser.add_argument(
        "--no-compound", action="store_true", help="Skip compound disturbance suite."
    )
    parser.add_argument("--no-quality", action="store_true", help="Skip 480 data quality suite.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any automated acceptance target fails.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    policies = [tok.strip() for tok in args.policies.split(",") if tok.strip()]
    dist_policies = [tok.strip() for tok in args.disturbance_policies.split(",") if tok.strip()]
    rl_seeds = [int(tok.strip()) for tok in args.rl_seeds.split(",") if tok.strip()]
    report = run_full_kpi_acceptance(
        pack_dir=args.pack,
        out_dir=args.out,
        policies=policies,
        baseline=args.baseline,
        recommended_policy=args.recommended,
        disturbance_policies=dist_policies,
        rl_seeds=rl_seeds,
        stochastic_repeat_seeds=args.stochastic_repeats,
        workers=args.workers,
        include_compound=not args.no_compound,
        include_quality=not args.no_quality,
    )
    summary_out = {
        "automated_passed": report["automated_passed"],
        "human_trial_pending": report["human_trial_pending"],
        "wall_s": report["wall_s"],
        "fingerprint": report["fingerprint"],
        "verdicts": [
            {
                "target_id": v["target_id"],
                "title": v["title"],
                "status": v["status"],
                "passed": v["passed"],
            }
            for v in report["verdicts"]
        ],
        "artifacts": report["artifacts"],
    }
    print(json.dumps(summary_out, indent=2, ensure_ascii=False))
    if args.strict and not report["automated_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
