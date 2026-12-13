"""The KPI of the fixed baseline on the data set, against the reference results the data set keeps.

``baseline_summary.csv`` and ``baseline_task_results.csv`` are what the data
set keeps as its reference. The evaluation of the baseline's run on a scenario
has to give exactly those: the summary of the scenario to the decimals the file
is written to, and each of the 1,200 rows of task results. That is what makes
the KPI comparable with every result that came before this system.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from portev.contracts import KpiSummary as WrittenSummary
from portev.contracts import KpiTaskResult as WrittenResult
from portev.dispatch import FcfsBaseline
from portev.eval import AS_THE_DATA_SET_WRITES_IT, DONE, Evaluation, evaluate
from portev.sim import COMPLETED, Assignment, Event, FleetWorld, SimScenario
from tests.support.fleet_run import load

THE_BASELINE = "fcfs_baseline"
TASK_COLUMNS = (
    "status",
    "vehicle_id",
    "release_min",
    "deadline_min",
    "task_start_min",
    "task_finish_min",
    "tardiness_min",
    "on_time",
    "charger_id",
    "charge_wait_min",
    "charge_kwh",
    "soc_before_pct",
    "soc_after_pct",
    "energy_kwh",
    "empty_distance_km",
)
WHOLE_NUMBERS = frozenset(
    {"task_count", "completed_tasks", "on_time_tasks", "charging_sessions", "reserve_violations"}
)


@pytest.fixture(scope="module")
def the_runs(fleet_scenarios: list[SimScenario]) -> dict[str, Evaluation]:
    """Every scenario of the data set run under the fixed baseline and evaluated."""
    runs = {}
    for scenario in fleet_scenarios:
        engine = load(scenario, FcfsBaseline(), seed=scenario.seed)
        events: list[Event] = []
        while True:
            step = engine.step_to()
            events.extend(step.events)
            if step.finished:
                break
        assert engine.outcome == COMPLETED
        runs[scenario.scenario_id] = evaluate(
            scenario,
            events,
            run_id=f"{scenario.scenario_id}-R1",
            policy=THE_BASELINE,
            seed=scenario.seed,
        )
    return runs


# --- the summary file -------------------------------------------------------------------------


def test_the_summary_of_every_scenario_is_the_one_the_data_set_keeps(
    the_runs: Mapping[str, Evaluation], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    reference = tables["baseline_summary"]

    assert len(the_runs) == len(reference) == 30
    for row in reference:
        came = the_runs[row["scenario_id"]]
        assert came.summary.scenario_id == row["scenario_id"]
        assert came.summary.load_regime == row["load_regime"]
        assert came.summary.policy == THE_BASELINE
        assert came.summary.seed == int(row["seed"])
        # Every measure the file has, to the decimals it is written to, has to be the file's.
        written = came.summary.as_the_data_set_writes_it()
        assert len(written) == 14
        for name, (column, _) in AS_THE_DATA_SET_WRITES_IT.items():
            want: float | int = int(row[column]) if name in WHOLE_NUMBERS else float(row[column])
            assert written[column] == want, (row["scenario_id"], column, written[column], want)


def test_the_summary_counts_what_the_data_set_counts(
    the_runs: Mapping[str, Evaluation], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    summaries = [came.summary for came in the_runs.values()]

    # Which makes 80.00% of the 1,200 tasks on time, over 214 charges, and nothing left undone.
    assert sum(one.task_count for one in summaries) == 1200
    assert sum(one.completed_tasks for one in summaries) == 1200
    assert sum(one.on_time_tasks for one in summaries) == 960
    assert sum(one.charging_sessions for one in summaries) == 214
    assert sum(one.reserve_violations for one in summaries) == 0
    assert sum(one.unassigned_tasks for one in summaries) == 0
    # As the summary file says of itself.
    reference = tables["baseline_summary"]
    assert sum(int(row["on_time_tasks"]) for row in reference) == 960
    assert sum(int(row["charging_sessions"]) for row in reference) == 214


# --- the task results file -----------------------------------------------------------------------


def test_every_task_result_is_the_one_the_data_set_keeps(
    the_runs: Mapping[str, Evaluation], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    reference = tables["baseline_task_results"]
    kept = {
        f"{task.scenario_id}/{task.task_id}": task.to_json()
        for came in the_runs.values()
        for task in came.tasks
    }

    assert len(kept) == len(reference) == 1200
    assert set(kept) == {f"{row['scenario_id']}/{row['task_id']}" for row in reference}
    for row in reference:
        got = kept[f"{row['scenario_id']}/{row['task_id']}"]
        for column in TASK_COLUMNS:
            value = got[column]
            text = row[column]
            if value is None:
                # An empty cell of the file is null here.
                assert text == "", (row["scenario_id"], row["task_id"], column)
            elif isinstance(value, bool):
                assert value == (text == "1"), (row["scenario_id"], row["task_id"], column)
            elif isinstance(value, str):
                assert value == text, (row["scenario_id"], row["task_id"], column, value)
            else:
                assert value == float(text), (row["scenario_id"], row["task_id"], column, value)


def test_what_is_read_off_the_events_is_what_the_plan_said(
    fleet_scenarios: list[SimScenario],
) -> None:
    # The plan the kernel fixed for a task and what is read off the run's events are two
    # readings of one run: nothing of the plan is lost in the events, and nothing is added.
    for scenario in fleet_scenarios:
        engine = load(scenario, FcfsBaseline(), seed=scenario.seed)
        events: list[Event] = []
        plans: dict[str, Assignment] = {}
        while True:
            step = engine.step_to()
            events.extend(step.events)
            for record in step.decisions:
                if isinstance(record.outcome, Assignment):
                    plans[record.outcome.task_id] = record.outcome
            if step.finished:
                break
        world = engine.world
        assert isinstance(world, FleetWorld)

        came = evaluate(scenario, events, run_id="R", policy=THE_BASELINE, seed=scenario.seed)
        assert len(plans) == len(came.tasks) == 40
        for task in came.tasks:
            plan = plans[task.task_id]
            assert task.status == DONE and world.tasks[task.task_id].status.value == DONE
            assert task.vehicle_id == plan.vehicle_id
            assert task.task_start_min == pytest.approx(plan.start_min)
            assert task.task_finish_min == pytest.approx(plan.finish_min)
            assert task.tardiness_min == pytest.approx(plan.tardiness_min)
            assert task.on_time == plan.on_time
            charge = plan.charge
            assert task.charger_id == (None if charge is None else charge.charger_id)
            assert task.charge_wait_min == pytest.approx(plan.charge_wait_min)
            assert task.charge_kwh == pytest.approx(0.0 if charge is None else charge.energy_kwh)
            assert task.soc_before_pct == pytest.approx(plan.soc_before_pct)
            assert task.soc_after_pct == pytest.approx(plan.soc_after_pct)
            assert task.energy_kwh == pytest.approx(plan.energy_kwh)
            assert task.empty_distance_km == pytest.approx(plan.empty_distance_km)


# --- the contracts, and the measures the data set has no column for -----------------------


def test_the_kpi_of_every_run_are_written_as_the_contracts_have_them(
    the_runs: Mapping[str, Evaluation],
) -> None:
    for came in the_runs.values():
        written = WrittenSummary.model_validate(came.summary.to_json())
        assert written.task_count == 40 and written.seed == came.summary.seed
        for task in came.tasks:
            row = WrittenResult.model_validate(task.to_json())
            assert row.scenario_id == came.summary.scenario_id
            assert (row.vehicle_id is None) == (row.status != DONE)


def test_the_measures_the_data_set_has_no_column_for(the_runs: Mapping[str, Evaluation]) -> None:
    for scenario_id, came in the_runs.items():
        summary = came.summary
        # Nothing was replanned in a run of the fixed baseline, and nothing was planted.
        assert summary.replan_latency_p50_ms is None
        assert summary.replan_latency_p95_ms is None
        assert summary.replan_latency_max_ms is None
        assert summary.quality_handling_rate_pct == 100.0
        # The data set has no tariff: the charging cost nothing.
        assert summary.energy_cost == 0.0
        assert 0.0 < summary.vehicle_utilization_pct <= 100.0, scenario_id
        assert summary.peak_charge_power_kw > 0.0, scenario_id
        assert len(came.sessions) == summary.charging_sessions
        assert sum(one.energy_kwh for one in came.sessions) == pytest.approx(
            summary.total_charge_delivered_kwh
        )
