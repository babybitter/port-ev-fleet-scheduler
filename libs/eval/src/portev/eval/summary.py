"""The KPI of a run, from what came of its tasks and its charges.

The measures are those of the KPI contract, which keeps the column names of
``baseline_summary.csv`` so that old results can be compared directly. How
they are figured follows the reference results of the data set, read off its
thirty rows (decision 0021):

- The rates are over all the tasks of the scenario, from 0 to 100.
- The tardiness of a task is taken as its result is written, to three decimals;
  the mean and the 90th percentile are figured over all the tasks from those,
  the percentile by nearest rank.
- The sums are of what the run did, to the last of its arithmetic.

What the data set has no column for is new: what the charging cost, the peak
power drawn, how much of their time the vehicles worked, how long replanning
took, and how the data quality cases planted were handled.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from portev.domain import Minutes
from portev.eval.results import (
    LEFT_ALONE,
    WRITTEN_AT,
    ChargeSession,
    TaskResult,
    WhatCameOfIt,
    read_off,
)
from portev.sim.events import Event
from portev.sim.scenario import SimScenario, TariffPeriod

AS_THE_DATA_SET_WRITES_IT: Mapping[str, tuple[str, int]] = {
    # The name in the contract: the column of baseline_summary.csv and its decimals.
    "task_count": ("task_count", 0),
    "completed_tasks": ("completed_tasks", 0),
    "completion_rate_pct": ("completion_rate_pct", 1),
    "on_time_tasks": ("on_time_tasks", 0),
    "on_time_completion_rate_pct": ("on_time_completion_rate_pct", 1),
    "mean_tardiness_min": ("mean_tardiness_min_all_completed", 3),
    "p90_tardiness_min": ("p90_tardiness_min", 3),
    "charging_sessions": ("charging_sessions", 0),
    "mean_charge_wait_min_per_session": ("mean_charge_wait_min_per_session", 3),
    "total_charge_queue_min": ("total_charge_queue_min", 3),
    "total_energy_used_kwh": ("total_energy_used_kwh", 3),
    "energy_per_completed_task_kwh": ("energy_per_completed_task_kwh", 4),
    "total_charge_delivered_kwh": ("total_charge_delivered_kwh", 3),
    "reserve_violations": ("reserve_violations", 0),
}
"""How ``baseline_summary.csv`` writes each measure the data set has."""


@dataclass(frozen=True, slots=True)
class QualityHandling:
    """How the data quality cases planted in a run were handled."""

    handled: int
    planted: int


@dataclass(frozen=True, slots=True)
class KpiSummary:
    """The KPI of one run on one scenario, as the KPI contract has it."""

    run_id: str
    scenario_id: str
    load_regime: str
    policy: str
    seed: int
    task_count: int
    completed_tasks: int
    completion_rate_pct: float
    on_time_tasks: int
    on_time_completion_rate_pct: float
    mean_tardiness_min: float
    p90_tardiness_min: float
    charging_sessions: int
    mean_charge_wait_min_per_session: float
    total_charge_queue_min: float
    total_energy_used_kwh: float
    energy_per_completed_task_kwh: float
    total_charge_delivered_kwh: float
    reserve_violations: int
    unassigned_tasks: int
    energy_cost: float
    peak_charge_power_kw: float
    vehicle_utilization_pct: float
    replan_latency_p50_ms: float | None
    replan_latency_p95_ms: float | None
    replan_latency_max_ms: float | None
    quality_handling_rate_pct: float

    def to_json(self) -> dict[str, object]:
        """The summary as the contract writes it."""
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "load_regime": self.load_regime,
            "policy": self.policy,
            "seed": self.seed,
            "task_count": self.task_count,
            "completed_tasks": self.completed_tasks,
            "completion_rate_pct": self.completion_rate_pct,
            "on_time_tasks": self.on_time_tasks,
            "on_time_completion_rate_pct": self.on_time_completion_rate_pct,
            "mean_tardiness_min": self.mean_tardiness_min,
            "p90_tardiness_min": self.p90_tardiness_min,
            "charging_sessions": self.charging_sessions,
            "mean_charge_wait_min_per_session": self.mean_charge_wait_min_per_session,
            "total_charge_queue_min": self.total_charge_queue_min,
            "total_energy_used_kwh": self.total_energy_used_kwh,
            "energy_per_completed_task_kwh": self.energy_per_completed_task_kwh,
            "total_charge_delivered_kwh": self.total_charge_delivered_kwh,
            "reserve_violations": self.reserve_violations,
            "unassigned_tasks": self.unassigned_tasks,
            "energy_cost": self.energy_cost,
            "peak_charge_power_kw": self.peak_charge_power_kw,
            "vehicle_utilization_pct": self.vehicle_utilization_pct,
            "replan_latency_ms": {
                "p50": self.replan_latency_p50_ms,
                "p95": self.replan_latency_p95_ms,
                "max": self.replan_latency_max_ms,
            },
            "quality_handling_rate_pct": self.quality_handling_rate_pct,
        }

    def as_the_data_set_writes_it(self) -> dict[str, int | float]:
        """The measures the data set has, as its summary file names and rounds them."""
        measures: Mapping[str, int | float] = {
            "task_count": self.task_count,
            "completed_tasks": self.completed_tasks,
            "completion_rate_pct": self.completion_rate_pct,
            "on_time_tasks": self.on_time_tasks,
            "on_time_completion_rate_pct": self.on_time_completion_rate_pct,
            "mean_tardiness_min": self.mean_tardiness_min,
            "p90_tardiness_min": self.p90_tardiness_min,
            "charging_sessions": self.charging_sessions,
            "mean_charge_wait_min_per_session": self.mean_charge_wait_min_per_session,
            "total_charge_queue_min": self.total_charge_queue_min,
            "total_energy_used_kwh": self.total_energy_used_kwh,
            "energy_per_completed_task_kwh": self.energy_per_completed_task_kwh,
            "total_charge_delivered_kwh": self.total_charge_delivered_kwh,
            "reserve_violations": self.reserve_violations,
        }
        return {
            column: round(measures[name], decimals)
            for name, (column, decimals) in AS_THE_DATA_SET_WRITES_IT.items()
        }


@dataclass(frozen=True, slots=True)
class Evaluation:
    """A run evaluated: its KPI, with what they were figured from."""

    summary: KpiSummary
    tasks: tuple[TaskResult, ...]
    sessions: tuple[ChargeSession, ...]


# --- percentiles -------------------------------------------------------------------------------


def nearest_rank(values: Sequence[float], share: float) -> float:
    """The least of `values` that has `share` of them up to and including itself.

    The ⌈share · n⌉-th from the bottom: what the reference results figured
    their 90th percentile by. Of forty tasks, the thirty-sixth least.
    """
    if not values:
        raise ValueError("the percentile of nothing is not a number")
    if not 0.0 < share <= 1.0:
        raise ValueError(f"a percentile is taken at a share of the values from 0 to 1, not {share}")
    from_the_bottom = math.ceil(share * len(values) - 1e-9)
    return sorted(values)[max(0, from_the_bottom - 1)]


def interpolated(values: Sequence[float], share: float) -> float:
    """The value `share` of the way up through `values`, those between joined by a straight line.

    The usual way with times: a 95th percentile of few times is then not
    simply the longest.
    """
    if not values:
        raise ValueError("the percentile of nothing is not a number")
    if not 0.0 <= share <= 1.0:
        raise ValueError(f"a percentile is taken at a share of the values from 0 to 1, not {share}")
    ordered = sorted(values)
    at = (len(ordered) - 1) * share
    low = math.floor(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (at - low) * (ordered[high] - ordered[low])


# --- what the new measures come to -------------------------------------------------------------


def cost_of(session: ChargeSession, tariff: Sequence[TariffPeriod]) -> float:
    """What a charge cost: its energy in each tariff period, at the price of that period.

    The energy is taken to come evenly over the minutes the charger was taken.
    A charge outside every period is had for nothing.
    """
    if session.end_min is None or session.end_min <= session.start_min:
        return 0.0
    length = session.end_min - session.start_min
    cost = 0.0
    for period in tariff:
        within = min(session.end_min, period.end_min) - max(session.start_min, period.start_min)
        if within > 0.0:
            cost += session.energy_kwh * within / length * period.price_per_kwh
    return cost


def peak_power(sessions: Sequence[ChargeSession]) -> float:
    """The most the chargers drew at once over the shift.

    It is had at the minute some charge began: until then, less was drawing.
    """
    most = 0.0
    for session in sessions:
        at = session.start_min
        drawing = [
            one.power_kw
            for one in sessions
            if one.start_min <= at and (one.end_min is None or at < one.end_min)
        ]
        most = max(most, float(sum(drawing)))
    return most


def handled_as_expected(quality: QualityHandling | None) -> float:
    """The share of the data quality cases planted that were handled as they should be.

    Of no case, all of them: a run with nothing planted has nothing mishandled.
    """
    if quality is None or quality.planted == 0:
        return 100.0
    if quality.handled < 0 or quality.planted < 0 or quality.handled > quality.planted:
        raise ValueError(
            f"{quality.handled} of {quality.planted} cases handled is not a share of them"
        )
    return 100.0 * quality.handled / quality.planted


def the_tardiness_of(task: TaskResult, shift_end: Minutes) -> float:
    """How late a task was, as the summary counts it.

    A task that is done is as late as its result says it is, to the decimals
    the result is written to. A task that was not done counts as finishing
    with the shift.
    """
    if task.is_done and task.tardiness_min is not None:
        return round(task.tardiness_min, WRITTEN_AT)
    return max(0.0, shift_end - task.deadline_min)


# --- the KPI of a run --------------------------------------------------------------------------


def summarise(
    scenario: SimScenario,
    came_of: WhatCameOfIt,
    *,
    run_id: str,
    policy: str,
    seed: int,
    replan_latency_ms: Sequence[float] = (),
    quality: QualityHandling | None = None,
) -> KpiSummary:
    """The KPI of a run from what came of it.

    `replan_latency_ms` is how long each replanning of the run took, in
    milliseconds of the clock on the wall, in the order they happened. The
    kernel knows nothing of that clock: whoever ran it measured it. `quality`
    is how many of the data quality cases planted in the run were handled as
    they should be; none says nothing was planted.
    """
    tasks = came_of.tasks
    sessions = came_of.sessions
    total = len(tasks)
    done = [task for task in tasks if task.is_done_in_the_shift]
    on_time = [task for task in done if task.on_time]
    left_alone = sum(1 for task in tasks if task.status == LEFT_ALONE)
    tardiness = [the_tardiness_of(task, scenario.shift_length_min) for task in tasks]
    queue = float(sum(session.wait_min for session in sessions))
    energy = came_of.energy_used_kwh
    available = float(scenario.shift_length_min) * len(scenario.vehicles)
    latencies = list(replan_latency_ms)
    # No more of the shift than the shift has: a rate over 100 would be a rounding of it.
    utilisation = min(100.0, 100.0 * came_of.working_min / available) if available else 0.0

    # No task, no rate: nothing over nothing is not a number, and is written as none.
    completion = 100.0 * len(done) / total if total else 0.0
    on_time_rate = 100.0 * len(on_time) / total if total else 0.0
    mean_tardiness = sum(tardiness) / total if total else 0.0
    p90_tardiness = nearest_rank(tardiness, 0.9) if total else 0.0

    return KpiSummary(
        run_id=run_id,
        scenario_id=scenario.scenario_id,
        load_regime=scenario.load_regime.value,
        policy=policy,
        seed=seed,
        task_count=total,
        completed_tasks=len(done),
        completion_rate_pct=completion,
        on_time_tasks=len(on_time),
        on_time_completion_rate_pct=on_time_rate,
        mean_tardiness_min=mean_tardiness,
        p90_tardiness_min=p90_tardiness,
        charging_sessions=len(sessions),
        mean_charge_wait_min_per_session=queue / len(sessions) if sessions else 0.0,
        total_charge_queue_min=queue,
        total_energy_used_kwh=energy,
        energy_per_completed_task_kwh=(
            sum(task.energy_kwh for task in done) / len(done) if done else 0.0
        ),
        total_charge_delivered_kwh=float(sum(session.energy_kwh for session in sessions)),
        reserve_violations=sum(1 for task in tasks if task.is_done and not task.reserve_kept),
        unassigned_tasks=left_alone,
        energy_cost=float(sum(cost_of(session, scenario.tariff) for session in sessions)),
        peak_charge_power_kw=peak_power(sessions),
        vehicle_utilization_pct=utilisation,
        replan_latency_p50_ms=interpolated(latencies, 0.5) if latencies else None,
        replan_latency_p95_ms=interpolated(latencies, 0.95) if latencies else None,
        replan_latency_max_ms=max(latencies) if latencies else None,
        quality_handling_rate_pct=handled_as_expected(quality),
    )


def evaluate(
    scenario: SimScenario,
    events: Sequence[Event],
    *,
    run_id: str,
    policy: str,
    seed: int,
    replan_latency_ms: Sequence[float] = (),
    quality: QualityHandling | None = None,
) -> Evaluation:
    """All there is to say of a run that ended: its tasks, its charges and its KPI."""
    came_of = read_off(scenario, events)
    return Evaluation(
        summarise(
            scenario,
            came_of,
            run_id=run_id,
            policy=policy,
            seed=seed,
            replan_latency_ms=replan_latency_ms,
            quality=quality,
        ),
        came_of.tasks,
        came_of.sessions,
    )
