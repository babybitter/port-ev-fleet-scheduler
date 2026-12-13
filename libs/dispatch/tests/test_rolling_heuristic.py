"""The rolling heuristic on the yard, and against the KPI of the prototype.

On the yard its rules are worked out by hand from the numbers of
``tests.support.yard``: a hop is one kilometre, two minutes and two kilowatt
hours empty, two and a half minutes loaded; a task takes ten minutes and one
kilowatt hour to handle and two kilowatt hours a kilometre loaded; a charger
delivers a kilowatt hour a minute; a battery is charged to 80%.

On the data set it has to give the KPI the prototype gave: of the 1,200 tasks
of the 30 scenarios, 90.17% on time, 2.194 minutes late on average and 12.386
kilowatt hours for each task done.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

import pytest
from pytest import approx

from portev.dispatch import (
    FcfsBaseline,
    RollingHeuristic,
    make,
    names,
    scored,
)
from portev.dispatch.fcfs import first_come_first_served
from portev.dispatch.rolling import in_the_window
from portev.domain import Minutes
from portev.eval import DONE, Evaluation, evaluate
from portev.sim import (
    COMPLETED,
    Action,
    Assignment,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    GiveUp,
    SimEngine,
    SimScenario,
    TaskStatus,
    TaskView,
)
from portev.sim.decisions import DecisionRecord
from tests.support.fleet_run import load
from tests.support.scenarios import SCENARIO_IDS
from tests.support.yard import a_task, a_vehicle, yard

V1 = a_vehicle("V1", "N1", 60.0)
"""V1 holds 60 kilowatt hours in the middle of the yard: well above its threshold."""


def decided(engine: SimEngine) -> list[DecisionRecord]:
    """Every decision from where the run stands to the end of the shift."""
    records: list[DecisionRecord] = []
    while True:
        step = engine.step_to()
        records.extend(step.decisions)
        if step.finished:
            return records


def planned(record: DecisionRecord) -> Assignment:
    """The plan a decision asked for."""
    plan = record.outcome
    assert isinstance(plan, Assignment)
    return plan


def given(records: Sequence[DecisionRecord]) -> list[tuple[str, str, str | None]]:
    """What was given in each decision: the task, the vehicle, and the charger if any."""
    return [
        (record.task_id or "", record.vehicle_id or "", record.charger_id) for record in records
    ]


def asked_of(records: Sequence[DecisionRecord]) -> list[tuple[str, str, str | None, float]]:
    """What each decision says it looked at over what it took: vehicle, charger and score."""
    return [
        (
            candidate.action.vehicle_id or "",
            candidate.action.task_id or "",
            candidate.action.charger_id,
            candidate.score if candidate.score is not None else float("nan"),
        )
        for record in records
        for candidate in record.candidates
    ]


def view(task_id: str, release_min: float, status: TaskStatus = TaskStatus.PENDING) -> TaskView:
    task = a_task(task_id, "N1", "N2", release_min=release_min, deadline_min=release_min + 100.0)
    return TaskView(task, status, None, None, None)


# --- what a way is worth, and what is in the window --------------------------------------------


def test_a_way_is_worth_what_it_costs_to_be_late_to_wait_to_use_and_to_finish() -> None:
    # V1 sets out at 3 for T0, released at 5, and is done at 17.5 on 5 kilowatt hours. A task
    # of priority 2, on time: 0.04 x 5 + 0.005 x 17.5 - 1.
    task = a_task("T0", "N2", "N3", release_min=5.0)
    (record,) = decided(load(yard((task,), vehicles=(V1,)), RollingHeuristic()))
    plan = planned(record)

    assert scored(task, plan) == (approx(-0.7125), 17.5, "", "V1", "T0")

    # Late by 7.5 minutes, the weight of a minute late by priority, the bonus by priority too.
    due_at_ten = replace(task, deadline_min=Minutes(10.0))
    assert scored(due_at_ten, plan)[0] == approx(15.0 - 0.7125)
    assert scored(replace(due_at_ten, priority=1), plan)[0] == approx(30.0 + 0.2875 - 2.0)
    assert scored(replace(due_at_ten, priority=3), plan)[0] == approx(7.5 + 0.2875)
    assert scored(replace(task, priority=1), plan)[0] == approx(0.2875 - 2.0)
    assert scored(replace(task, priority=3), plan)[0] == approx(0.2875)

    # Four minutes waited at a charger are worth 0.55 each. V0 has 19, too little to go
    # straight: it is at C2 from 2, which opens at 6, is charged to 80, and is done at 81.5.
    waiting = yard(
        (a_task("T0", "N2", "N3"),),
        vehicles=(a_vehicle("V0", "N1", 19.0),),
        chargers=(("C0", "N2"),),
        chargers_from={"C0": 6.0},
    )
    (record,) = decided(load(waiting, RollingHeuristic()))
    plan = planned(record)
    assert (plan.charge_wait_min, plan.energy_kwh, plan.finish_min) == (4.0, 5.0, 81.5)
    assert scored(waiting.tasks["T0"], plan)[0] == approx(2.2 + 0.2 + 0.4075 - 1.0)


def test_the_window_reaches_twenty_minutes_ahead_of_the_first_task_waiting() -> None:
    waiting = first_come_first_served(
        [
            view("T5", 25.0),
            view("T0", 0.0),
            view("T3", 20.0, TaskStatus.RELEASED),
            view("T4", 20.1),
            view("T1", 5.0),
            view("T2", 19.9),
        ]
    )

    assert [one.task_id for one in in_the_window(waiting)] == ["T0", "T1", "T2", "T3"]
    assert in_the_window([]) == []


def test_the_window_is_measured_from_the_first_task_still_waiting() -> None:
    later = first_come_first_served(
        [view("T2", 120.1), view("T0", 100.0), view("T1", 120.0), view("T9", 100.0)]
    )

    assert [one.task_id for one in in_the_window(later)] == ["T0", "T9", "T1"]


# --- which task, which vehicle, which way ---------------------------------------------------------


def test_of_everything_in_the_window_the_way_with_the_lowest_score_is_taken() -> None:
    # Both vehicles stand at the origin of both tasks. Doing T0 is worth -0.8175; doing T1,
    # of the first priority, is worth 0.04 x 5 + 0.005 x 20 - 2, which is -1.7. So T1 is given
    # first, though T0 is released first, and T0 goes to the vehicle left.
    scenario = yard(
        (a_task("T0", "N1", "N2"), a_task("T1", "N1", "N3", release_min=5.0, priority=1)),
        vehicles=(a_vehicle("V0", "N1", 60.0), a_vehicle("V1", "N1", 60.0)),
    )

    records = decided(load(scenario, RollingHeuristic()))

    assert given(records) == [("T1", "V0", None), ("T0", "V1", None)]
    first = planned(records[0])
    assert (first.start_min, first.finish_min, first.energy_kwh) == (5.0, 20.0, 5.0)
    # What it was chosen over: the same task by the other vehicle, then T0.
    assert asked_of(records[:1]) == [
        ("V1", "T1", None, approx(-1.7)),
        ("V0", "T0", None, approx(-0.8175)),
    ]
    assert records[0].rationale == (
        "V0 takes T1 straight: score -1.7, the lowest of the 4 ways that can be done over"
        " the 2 tasks within twenty minutes; it finishes at 20.0 minutes, on time"
    )


def test_the_baseline_would_have_taken_them_the_other_way_round() -> None:
    scenario = yard(
        (a_task("T0", "N1", "N2"), a_task("T1", "N1", "N3", release_min=5.0, priority=1)),
        vehicles=(a_vehicle("V0", "N1", 60.0), a_vehicle("V1", "N1", 60.0)),
    )

    records = decided(load(scenario, FcfsBaseline()))

    # The baseline takes the task released first; the heuristic the one that is worth the
    # most. V0 takes the first task either way, and V1 the second.
    assert given(records) == [("T0", "V0", None), ("T1", "V1", None)]


def test_a_vehicle_goes_straight_under_its_threshold_when_that_scores_better() -> None:
    # V0 has 34, one under its threshold. Straight it is done at 12.5; by C2, where it stands,
    # it is charged to 80 first and done at 58.5. The task is on time either way, and going
    # straight is worth more than the battery it would have after.
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N2", 34.0),))

    (record,) = decided(load(scenario, RollingHeuristic()))

    plan = planned(record)
    assert record.charger_id is None
    assert (plan.start_min, plan.finish_min, plan.soc_after_pct) == (0.0, 12.5, 31.0)
    # The chargers were looked at, since the battery is under its threshold.
    assert [(one[0], one[2], one[3]) for one in asked_of([record])] == [
        ("V0", "C2", approx(-0.5875)),
        ("V0", "C0", approx(-0.2075)),
    ]
    # The baseline would have charged first.
    (other,) = decided(load(scenario, FcfsBaseline()))
    assert other.charger_id == "C2"


@pytest.mark.parametrize(
    ("soc_pct", "chargers_looked_at"), [(60.0, 0), (46.0, 0), (45.0, 2), (40.0, 2)]
)
def test_the_chargers_are_looked_at_for_a_battery_within_ten_points_of_its_threshold(
    soc_pct: float, chargers_looked_at: int
) -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V1", "N1", soc_pct),))

    (record,) = decided(load(scenario, RollingHeuristic()))

    assert record.charger_id is None
    assert len(record.candidates) == chargers_looked_at
    assert all(candidate.action.charger_id is not None for candidate in record.candidates)


def test_of_two_chargers_the_one_that_finishes_earlier_is_taken_when_straight_cannot_be_done() -> (
    None
):
    # V0 has 19: going straight would leave it under its reserve. By C2, at the origin, it is
    # charged from 2 to 65 and done at 77.5; by C0 it would have to come back two hops.
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 19.0),))

    (record,) = decided(load(scenario, RollingHeuristic()))

    plan = planned(record)
    charge = plan.charge
    assert charge is not None
    assert (charge.charger_id, charge.start_min, charge.end_min, charge.energy_kwh) == (
        "C2",
        2.0,
        65.0,
        63.0,
    )
    assert (plan.start_min, plan.finish_min) == (65.0, 77.5)
    assert asked_of([record]) == [("V0", "T0", "C0", approx(-0.2325))]


def test_of_two_vehicles_alike_the_lower_number_is_taken() -> None:
    scenario = yard(
        (a_task("T0", "N2", "N3"),),
        vehicles=(a_vehicle("V1", "N1", 60.0), a_vehicle("V0", "N1", 60.0)),
    )

    (record,) = decided(load(scenario, RollingHeuristic()))

    assert record.vehicle_id == "V0"
    assert asked_of([record]) == [("V1", "T0", None, approx(-0.7275))]


def test_of_two_chargers_alike_the_lower_number_is_taken() -> None:
    # Both chargers stand at the origin and are free from the start.
    scenario = yard(
        (a_task("T0", "N2", "N3"),),
        vehicles=(a_vehicle("V0", "N1", 19.0),),
        chargers=(("C1", "N2"), ("C0", "N2")),
    )

    (record, *_) = decided(load(scenario, RollingHeuristic()))

    assert record.charger_id == "C0"
    assert [one.action.charger_id for one in record.candidates] == ["C1"]


def test_what_cannot_be_done_is_left_alone_once_nothing_else_can() -> None:
    # A battery of 8 kilowatt hours: T0 takes 7, and a charger and back takes more still. T1
    # takes 3, and is given first; T0 is left without a vehicle when it is the only task left
    # in the window.
    small = a_vehicle("V9", "N0", 90.0, capacity=8.0)
    scenario = yard((a_task("T0", "N0", "N3"), a_task("T1", "N0", "N1")), vehicles=(small,))

    records = decided(load(scenario, RollingHeuristic()))

    assert given(records) == [("T1", "V9", None), ("T0", "", None)]
    first, second = records
    assert first.rationale == (
        "V9 takes T1 straight: score -0.818, the lowest of the 1 ways that can be done over"
        " the 2 tasks within twenty minutes; it finishes at 12.5 minutes, on time"
    )
    assert isinstance(second.action, GiveUp)
    assert second.rationale == (
        "no vehicle can do any of the 1 tasks in the window: 3 ways looked at for T0 alone,"
        " and none can"
    )
    # Every way that could not be done is kept, with why.
    assert [(one.action.charger_id, type(one.outcome).__name__) for one in second.candidates] == [
        (None, "Refused"),
        ("C0", "Refused"),
        ("C2", "Refused"),
    ]


def test_a_task_an_outage_gives_back_is_given_again_against_the_run_as_it_then_stands() -> None:
    # V0 has 19 at C2: going straight would leave it under its reserve, so it is charged from
    # 0 to 61. C2 goes out at 10, with 29 in the battery: above the reserve, going straight
    # is now the best way, though the battery is under its threshold.
    scenario = yard((a_task("T0", "N2", "N0"),), vehicles=(a_vehicle("V0", "N2", 19.0),))
    engine = load(scenario, RollingHeuristic())
    records = list(engine.step_to().decisions)
    engine.inject(
        Disturbance(
            "D1",
            DisturbanceType.CHARGER_OUTAGE,
            Minutes(10.0),
            Minutes(40.0),
            "C2",
            1.0,
            DisturbanceUnit.CHARGER_COUNT,
        )
    )

    records += decided(engine)

    assert [(record.t, *one) for record, one in zip(records, given(records), strict=True)] == [
        (0.0, "T0", "V0", "C2"),
        (10.0, "T0", "V0", None),
    ]
    again = planned(records[1])
    assert (again.start_min, again.finish_min) == (10.0, 25.0)
    assert again.soc_before_pct == approx(29.0)


# --- the policy by name --------------------------------------------------------------------------


def test_the_heuristic_is_made_by_name_and_says_its_name() -> None:
    assert "rolling_heuristic" in names()

    first, again = make("rolling_heuristic"), make("rolling_heuristic")

    assert isinstance(first, RollingHeuristic)
    assert first is not again
    assert (first.name, first.version) == ("rolling_heuristic", "1.0.0")


def test_the_seed_is_nothing_to_the_heuristic(fleet_scenarios: list[SimScenario]) -> None:
    scenario = next(one for one in fleet_scenarios if one.scenario_id == "S017")

    def played(seed: int) -> list[tuple[Action, Assignment]]:
        return [
            (record.action, planned(record))
            for record in decided(load(scenario, RollingHeuristic(), seed=seed))
        ]

    assert len(played(1)) == 40
    assert played(1) == played(20261210) == played(0)


# --- the KPI of the prototype -----------------------------------------------------------------


def pooled(runs: Mapping[str, Evaluation], regimes: set[str]) -> dict[str, float]:
    """The KPI of the runs on the scenarios of `regimes`, figured over all their tasks."""
    summaries = [came.summary for came in runs.values() if came.summary.load_regime in regimes]
    tasks = sum(one.task_count for one in summaries)
    done = sum(one.completed_tasks for one in summaries)
    sessions = sum(one.charging_sessions for one in summaries)
    return {
        "tasks": tasks,
        "done": done,
        "on_time_pct": 100.0 * sum(one.on_time_tasks for one in summaries) / tasks,
        "mean_tardiness_min": sum(one.mean_tardiness_min * one.task_count for one in summaries)
        / tasks,
        "energy_per_task_kwh": sum(
            one.energy_per_completed_task_kwh * one.completed_tasks for one in summaries
        )
        / done,
        "charging_sessions": sessions,
        "queue_min_per_session": sum(one.total_charge_queue_min for one in summaries) / sessions,
        "reserve_violations": sum(one.reserve_violations for one in summaries),
        "unassigned_tasks": sum(one.unassigned_tasks for one in summaries),
    }


@pytest.fixture(scope="module")
def the_runs(fleet_scenarios: list[SimScenario]) -> dict[str, Evaluation]:
    """Every scenario of the data set run under the rolling heuristic, and evaluated."""
    runs = {}
    for scenario in fleet_scenarios:
        engine = load(scenario, make("rolling_heuristic"), seed=scenario.seed)
        events = []
        while True:
            step = engine.step_to()
            events.extend(step.events)
            if step.finished:
                break
        runs[scenario.scenario_id] = evaluate(
            scenario,
            events,
            run_id=f"{scenario.scenario_id}-R1",
            policy="rolling_heuristic",
            seed=scenario.seed,
        )
    return runs


def test_on_the_data_set_the_heuristic_gives_the_kpi_of_the_prototype(
    the_runs: dict[str, Evaluation],
) -> None:
    all_tasks = pooled(the_runs, {"normal", "peak", "stress"})

    assert (all_tasks["tasks"], all_tasks["done"]) == (1200, 1200)
    assert round(all_tasks["on_time_pct"], 2) == 90.17
    assert round(all_tasks["mean_tardiness_min"], 3) == 2.194
    assert round(all_tasks["energy_per_task_kwh"], 3) == 12.386
    # All of it done within the shift, with nothing left without a vehicle and the reserve kept.
    assert (all_tasks["reserve_violations"], all_tasks["unassigned_tasks"]) == (0.0, 0.0)
    assert all(task.status == DONE for came in the_runs.values() for task in came.tasks)
    assert all_tasks["charging_sessions"] == 82


@pytest.mark.parametrize(
    ("regimes", "on_time_pct", "mean_tardiness_min", "energy_per_task_kwh"),
    [
        ({"normal"}, 98.00, 0.275, 12.025),
        ({"peak"}, 91.75, 1.356, 12.756),
        ({"stress"}, 80.75, 4.952, 12.379),
    ],
)
def test_by_load_the_heuristic_gives_the_kpi_of_the_prototype(
    the_runs: dict[str, Evaluation],
    regimes: set[str],
    on_time_pct: float,
    mean_tardiness_min: float,
    energy_per_task_kwh: float,
) -> None:
    by_load = pooled(the_runs, regimes)

    assert by_load["tasks"] == 400
    assert round(by_load["on_time_pct"], 2) == on_time_pct
    assert round(by_load["mean_tardiness_min"], 3) == mean_tardiness_min
    assert round(by_load["energy_per_task_kwh"], 3) == energy_per_task_kwh


def test_the_heuristic_does_better_than_the_fixed_baseline_on_every_measure(
    the_runs: dict[str, Evaluation], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    ours = pooled(the_runs, {"normal", "peak", "stress"})
    reference = tables["baseline_summary"]
    tasks = sum(int(row["task_count"]) for row in reference)
    done = sum(int(row["completed_tasks"]) for row in reference)

    assert tasks == done == 1200
    # 80.00% on time against 90.17%, 5.611 minutes late against 2.194, 14.169 kilowatt hours
    # against 12.386 for each task done.
    assert 100.0 * sum(int(row["on_time_tasks"]) for row in reference) / tasks == 80.0
    assert ours["on_time_pct"] > 80.0
    assert (
        sum(
            float(row["mean_tardiness_min_all_completed"]) * int(row["task_count"])
            for row in reference
        )
        / tasks
    ) == approx(5.611, abs=0.001)
    assert ours["mean_tardiness_min"] < 5.611
    assert (
        sum(
            float(row["energy_per_completed_task_kwh"]) * int(row["completed_tasks"])
            for row in reference
        )
        / done
    ) == approx(14.169, abs=0.001)
    assert ours["energy_per_task_kwh"] < 14.169


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_on_every_scenario_the_whole_plan_is_made_at_the_first_decision_point(
    fleet_scenarios: list[SimScenario], scenario_id: str
) -> None:
    scenario = next(one for one in fleet_scenarios if one.scenario_id == scenario_id)
    engine = load(scenario, RollingHeuristic(), seed=scenario.seed)

    first = engine.step_to()

    assert len(first.decisions) == 40
    assert all(isinstance(record.outcome, Assignment) for record in first.decisions)
    assert len({record.task_id for record in first.decisions}) == 40
    # After that the run only carries the plan out: nothing more is asked for, not even where
    # the tasks are released.
    assert decided(engine) == []
    assert engine.outcome == COMPLETED


def test_every_run_is_evaluated_under_the_heuristic_s_name_and_its_scenario_s_seed(
    the_runs: dict[str, Evaluation],
) -> None:
    for came in the_runs.values():
        assert came.summary.replan_latency_p50_ms is None
        assert came.summary.policy == "rolling_heuristic"
        assert came.summary.seed == int(came.summary.scenario_id[1:]) + 20261209
