"""The fixed baseline on the yard, and against the reference results of the data set.

On the yard its rules are worked out by hand from the numbers of
``tests.support.yard``: a hop is one kilometre, two minutes and two kilowatt
hours empty, two and a half minutes loaded; a task takes ten minutes and one
kilowatt hour to handle and two kilowatt hours a kilometre loaded; a charger
delivers a kilowatt hour a minute; a battery is charged to 80%.

On the data set the baseline has to give the task results the data set keeps
as its reference, the 1,200 rows of ``baseline_task_results.csv``. That is
what makes it the anchor every other policy is compared with.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, cast

import pytest

from portev.dispatch import FcfsBaseline, first_come_first_served, ranked
from portev.dispatch.fcfs import asked
from portev.domain import Minutes
from portev.sim import (
    COMPLETED,
    Action,
    Assign,
    Assignment,
    DecisionContext,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    Event,
    FleetWorld,
    GiveUp,
    Refused,
    SimEngine,
    SimError,
    SimScenario,
    TaskStatus,
    TaskView,
)
from portev.sim.decisions import DecisionRecord
from portev.sim.fleet import UNASSIGNED
from tests.support.fleet_run import load, plans_of
from tests.support.scenarios import SCENARIO_IDS
from tests.support.yard import a_task, a_vehicle, yard

V1 = a_vehicle("V1", "N1", 60.0)
"""V1 holds 60 kilowatt hours in the middle of the yard: well above its threshold."""


def the_first_decision(scenario: SimScenario) -> DecisionRecord:
    """The one decision the baseline makes as the run starts on `scenario`."""
    engine = load(scenario, FcfsBaseline())
    (record,) = engine.step_to().decisions
    return record


def decisions_till_the_end(engine: SimEngine) -> list[DecisionRecord]:
    """Every decision from where the run stands to the end of the shift."""
    records: list[DecisionRecord] = []
    while not (step := engine.step_to()).finished:
        records.extend(step.decisions)
    return records


def planned(record: DecisionRecord) -> Assignment:
    """The plan a decision asked for."""
    plan = record.outcome
    assert isinstance(plan, Assignment)
    return plan


def the_one(events: Sequence[Event], type: str, entity: str) -> Event:
    (found,) = [one for one in events if one.type == type and one.entity == entity]
    return found


# --- the plan is fixed as the run starts -------------------------------------------------------


def test_the_whole_plan_is_made_at_the_first_decision_point() -> None:
    engine = load(
        yard(
            (a_task("T0", "N2", "N3", release_min=5.0), a_task("T1", "N3", "N2", release_min=6.0)),
            vehicles=(V1,),
        ),
        FcfsBaseline(),
    )

    first = engine.step_to()

    assert [record.task_id for record in first.decisions] == ["T0", "T1"]
    t0, t1 = (planned(record) for record in first.decisions)
    # V1 sets out two minutes before T0 is released, to be at N2 as it is. T1 begins where
    # T0 leaves it, the minute it is done with it.
    assert (t0.depart_min, t0.start_min, t0.finish_min) == (3.0, 5.0, 17.5)
    assert (t1.depart_min, t1.start_min, t1.finish_min) == (17.5, 17.5, 30.0)
    # Nothing is left to decide after that: the run only carries the plan out.
    assert decisions_till_the_end(engine) == []
    assert engine.outcome == COMPLETED


def test_tasks_are_taken_as_they_are_released_then_by_priority_then_by_number() -> None:
    def view(task_id: str, release_min: float, priority: int, status: TaskStatus) -> TaskView:
        task = a_task(task_id, "N0", "N1", release_min=release_min, priority=priority)
        return TaskView(task, status, None, None, None)

    views = [
        view("T0", 5.0, 1, TaskStatus.PENDING),
        view("T1", 5.0, 3, TaskStatus.PENDING),
        view("T2", 5.0, 3, TaskStatus.RELEASED),
        view("T3", 2.0, 1, TaskStatus.PENDING),
        view("T4", 0.5, 3, TaskStatus.ASSIGNED),
        view("T5", 0.25, 3, TaskStatus.UNASSIGNED),
        view("T6", 1.0, 2, TaskStatus.RELEASED),
    ]

    # Those given already, or left without a vehicle, are not to be given.
    assert [one.task_id for one in first_come_first_served(views)] == ["T6", "T3", "T1", "T2", "T0"]
    assert first_come_first_served([]) == []


def test_a_task_an_outage_gives_back_is_given_again_against_the_run_as_it_then_stands() -> None:
    engine = load(
        yard((a_task("T0", "N2", "N0"),), vehicles=(a_vehicle("V0", "N2", 30.0),)), FcfsBaseline()
    )
    (first,) = engine.step_to().decisions
    before = planned(first)
    assert before.charge is not None
    # At 30 the vehicle charges first, where it stands: from 0 to 50. The task is done at 65.
    assert (before.charger_id, before.charge.end_min, before.start_min, before.finish_min) == (
        "C2",
        50.0,
        50.0,
        65.0,
    )

    engine.inject(
        Disturbance(
            "D1",
            DisturbanceType.CHARGER_OUTAGE,
            Minutes(10.0),
            Minutes(50.0),
            "C2",
            1.0,
            DisturbanceUnit.CHARGER_COUNT,
        )
    )
    (again,) = decisions_till_the_end(engine)

    # Cut off at 10 with 40 in its battery, which is above its threshold. The vehicle stands
    # where the task starts, and begins at once.
    plan = planned(again)
    assert (again.t, again.charger_id, plan.soc_before_pct) == (10.0, None, 40.0)
    assert (plan.depart_min, plan.start_min, plan.finish_min) == (10.0, 10.0, 25.0)


# --- which ways are candidates -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("soc_pct", "charger_id", "start_min", "finish_min"),
    [
        (36.0, None, 2.0, 14.5),
        # At the threshold the vehicle charges first, though going straight could be done.
        (35.0, "C2", 49.0, 61.5),
        (20.0, "C2", 64.0, 76.5),
    ],
)
def test_a_vehicle_goes_straight_only_when_its_battery_is_above_its_threshold(
    soc_pct: float, charger_id: str | None, start_min: float, finish_min: float
) -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", soc_pct),))
    record = the_first_decision(scenario)
    plan = planned(record)

    assert (record.charger_id, plan.start_min, plan.finish_min) == (
        charger_id,
        start_min,
        finish_min,
    )
    straight = [one for one in record.candidates if one.action.charger_id is None]
    if soc_pct > 35.0:
        # Straight is the only candidate: no charger is looked at.
        assert record.candidates == ()
    else:
        # Going straight could have been done, and was passed over; so was the other charger.
        assert len(straight) == 1
        assert isinstance(straight[0].outcome, Assignment)
        assert [one.action.charger_id for one in record.candidates] == ["C0", None]


def test_what_a_charge_comes_to_is_written_as_the_results_have_it() -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 20.0),))
    plan = planned(the_first_decision(scenario))
    charge = plan.charge
    assert charge is not None

    # One hop to C2 with 18 left, charged to 80: 62 minutes from the minute it gets there.
    assert (charge.arrive_min, charge.start_min, charge.end_min, charge.wait_min) == (
        2.0,
        2.0,
        64.0,
        0.0,
    )
    assert (charge.energy_kwh, charge.soc_before_pct, charge.soc_after_pct) == (62.0, 18.0, 80.0)
    # The SOC before the charge is what the vehicle had where it stood.
    assert (plan.soc_before_pct, plan.soc_after_pct) == (20.0, 77.0)
    # The way to the charger is part of the energy and of the distance driven empty.
    assert (plan.energy_kwh, plan.empty_distance_km) == (5.0, 1.0)


# --- how candidates are ranked -----------------------------------------------------------------


def test_of_all_the_ways_the_one_that_finishes_earliest_is_taken() -> None:
    vehicles = (a_vehicle("V0", "N0", 60.0), a_vehicle("V1", "N2", 60.0))
    record = the_first_decision(yard((a_task("T0", "N2", "N3"),), vehicles=vehicles))

    # V1 is at the origin and begins at once; V0 is two hops off and begins at 4.
    assert record.vehicle_id == "V1"
    assert planned(record).finish_min == 12.5
    (other,) = record.candidates
    assert (other.action.vehicle_id, other.score) == ("V0", 16.5)


def test_of_two_ways_that_finish_together_the_one_that_waits_less_is_taken() -> None:
    # C0 is at the origin and opens at 6; C1 is two hops off and open from the start. Both
    # finish the task at 65.5. C0 waits four minutes for the charger, and has the lower number.
    scenario = yard(
        (a_task("T0", "N2", "N3"),),
        vehicles=(a_vehicle("V0", "N1", 35.0),),
        chargers=(("C0", "N2"), ("C1", "N0")),
        chargers_from={"C0": 6.0},
    )
    record = the_first_decision(scenario)

    assert record.charger_id == "C1"
    plan = planned(record)
    assert plan.charge is not None
    assert (plan.charge.wait_min, plan.start_min, plan.finish_min) == (0.0, 53.0, 65.5)
    # Passed over: the way by C0, which waits, and going straight, which could have been done.
    passed_over, going_straight = record.candidates
    assert passed_over.action.charger_id == "C0"
    assert isinstance(passed_over.outcome, Assignment)
    other = passed_over.outcome.charge
    assert other is not None
    assert (other.wait_min, passed_over.outcome.finish_min) == (4.0, 65.5)
    assert going_straight.action.charger_id is None


def test_of_two_ways_that_finish_and_wait_together_the_lower_charger_is_taken() -> None:
    # Two chargers at the origin, alike in everything but their number.
    scenario = yard(
        (a_task("T0", "N2", "N3"),),
        vehicles=(a_vehicle("V0", "N1", 35.0),),
        chargers=(("C1", "N2"), ("C0", "N2")),
    )
    record = the_first_decision(scenario)

    assert record.charger_id == "C0"
    assert planned(record).finish_min == 61.5


def test_of_two_vehicles_alike_in_everything_the_lower_number_is_taken() -> None:
    vehicles = (a_vehicle("V1", "N1", 60.0), a_vehicle("V0", "N1", 60.0))
    record = the_first_decision(yard((a_task("T0", "N2", "N3"),), vehicles=vehicles))

    assert record.vehicle_id == "V0"
    (other,) = record.candidates
    assert (other.action.vehicle_id, other.score) == ("V1", 14.5)


def test_a_finish_is_ranked_as_the_results_are_written_to_three_decimals() -> None:
    plan = planned(the_first_decision(yard((a_task("T0", "N2", "N3"),), vehicles=(V1,))))

    together = replace(plan, vehicle_id="V0", finish_min=12.5004)
    earlier = replace(plan, vehicle_id="V1", finish_min=12.4996)
    # Less than half a unit of the third decimal apart: they finish together, and the lower
    # vehicle number decides, though V1 finishes the earlier of the two.
    assert ranked(together) < ranked(earlier)

    # A unit of the third decimal apart is not together.
    assert ranked(replace(plan, vehicle_id="V0", finish_min=12.5006)) > ranked(earlier)


# --- what cannot be done, and what the choice is explained by ---------------------------------


def test_a_task_no_vehicle_can_do_is_left_without_one_and_every_way_is_kept() -> None:
    # A battery of 8 kilowatt hours: the task takes 7, and a charger and back takes more still.
    small = a_vehicle("V9", "N0", 90.0, capacity=8.0)
    engine = load(yard((a_task("T0", "N0", "N3"),), vehicles=(small,)), FcfsBaseline())
    world = engine.world
    assert isinstance(world, FleetWorld)

    first = engine.step_to()
    (record,) = first.decisions

    assert record.action == GiveUp(
        "T0", "no_feasible_vehicle", "no vehicle can do T0: 3 ways looked at, and none can"
    )
    assert (record.outcome, record.accepted) == (None, True)
    assert [one.action.charger_id for one in record.candidates] == [None, "C0", "C2"]
    assert all(isinstance(one.outcome, Refused) for one in record.candidates)
    straight = record.candidates[0].outcome
    assert isinstance(straight, Refused)
    assert straight.reason == (
        "vehicle V9 would finish task T0 with 2.50% in its battery, below its reserve of 15.00%"
    )
    assert world.tasks["T0"].status is TaskStatus.UNASSIGNED
    assert the_one(first.events, UNASSIGNED, "T0").payload == {
        "task_id": "T0",
        "vehicle_id": None,
        "reason": "no_feasible_vehicle",
    }
    # It is not looked at again.
    assert decisions_till_the_end(engine) == []


class AnswersNothing:
    """A context whose world says nothing of anything: what no world does of an assignment."""

    def preview(self, action: Action) -> None:
        return None


def test_a_world_that_says_nothing_of_an_assignment_is_not_guessed_at() -> None:
    with pytest.raises(SimError) as silent:
        asked(cast(DecisionContext, AnswersNothing()), Assign("V0", "T0"))

    assert str(silent.value) == (
        "nothing is said of giving task T0 to vehicle V0,"
        " and an assignment is answered with a plan or a refusal"
    )


def test_what_the_choice_was_made_over_is_kept_with_it_and_said_in_a_sentence() -> None:
    vehicles = (
        a_vehicle("V0", "N0", 60.0),
        a_vehicle("V1", "N2", 60.0),
        a_vehicle("V2", "N3", 18.0),
    )
    record = the_first_decision(yard((a_task("T0", "N2", "N3"),), vehicles=vehicles))

    assert (
        record.rationale
        == "V1 has the earliest finish of the 3 ways that can do T0: 12.5 minutes, straight"
    )
    # The other ways that could have done it, best first; then those that could not.
    assert [
        (one.action.vehicle_id, one.action.charger_id, one.score) for one in record.candidates
    ] == [
        ("V0", None, 16.5),
        ("V2", "C2", 78.5),
        ("V2", None, None),
        ("V2", "C0", None),
    ]
    nearer, by_charger, straight, far = (one.outcome for one in record.candidates)
    assert isinstance(nearer, Assignment)
    assert isinstance(by_charger, Assignment)
    assert isinstance(straight, Refused)
    assert isinstance(far, Refused)


def test_a_choice_by_way_of_a_charger_says_so() -> None:
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=(a_vehicle("V0", "N1", 35.0),))

    record = the_first_decision(scenario)

    assert record.rationale == (
        "V0 has the earliest finish of the 2 ways that can do T0: 61.5 minutes,"
        " by way of charger C2"
    )


def test_the_seed_is_nothing_to_the_baseline(fleet_scenarios: list[SimScenario]) -> None:
    scenario = next(one for one in fleet_scenarios if one.scenario_id == "S017")

    def played(seed: int) -> list[tuple[str, str, float, float]]:
        plans = plans_of(load(scenario, FcfsBaseline(), seed=seed)).values()
        return [(plan.task_id, plan.vehicle_id, plan.start_min, plan.finish_min) for plan in plans]

    assert len(played(1)) == 40
    assert played(1) == played(20261210) == played(0)


# --- the reference results of the data set -----------------------------------------------------


def as_written(plan: Assignment, status: str) -> dict[str, Any]:
    """What a run keeps of a task, as the columns of ``baseline_task_results.csv`` have it.

    Every number is rounded to the decimals its column is written to.
    """
    charge = plan.charge
    return {
        "vehicle_id": plan.vehicle_id,
        "status": status,
        "task_start_min": round(plan.start_min, 3),
        "task_finish_min": round(plan.finish_min, 3),
        "tardiness_min": round(plan.tardiness_min, 3),
        "on_time": 1 if plan.on_time else 0,
        "charger_id": "" if charge is None else charge.charger_id,
        "charge_wait_min": round(plan.charge_wait_min, 3),
        "charge_kwh": 0.0 if charge is None else round(charge.energy_kwh, 3),
        "soc_before_pct": round(plan.soc_before_pct, 3),
        "soc_after_pct": round(plan.soc_after_pct, 3),
        "energy_kwh": round(plan.energy_kwh, 3),
        "empty_distance_km": round(plan.empty_distance_km, 4),
    }


def test_every_task_result_is_the_one_the_data_set_keeps(
    fleet_scenarios: list[SimScenario], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    kept: dict[str, dict[str, Any]] = {}
    for scenario in fleet_scenarios:
        engine = load(scenario, FcfsBaseline())
        plans = plans_of(engine)
        world = engine.world
        assert isinstance(world, FleetWorld)
        assert engine.outcome == COMPLETED
        for task_id, plan in plans.items():
            kept[f"{scenario.scenario_id}/{task_id}"] = as_written(
                plan, world.tasks[task_id].status.value
            )

    reference = tables["baseline_task_results"]
    assert len(kept) == len(reference) == 1200
    assert set(kept) == {f"{row['scenario_id']}/{row['task_id']}" for row in reference}
    for row in reference:
        got = kept[f"{row['scenario_id']}/{row['task_id']}"]
        for column, value in got.items():
            want: object = row[column]
            if isinstance(value, float):
                want = float(want)
            elif isinstance(value, int):
                want = int(want)
            assert value == want, (row["scenario_id"], row["task_id"], column, value, want)


def test_the_run_counts_what_the_summary_of_the_data_set_counts(
    fleet_scenarios: list[SimScenario], tables: Mapping[str, list[dict[str, str]]]
) -> None:
    summary = {row["scenario_id"]: row for row in tables["baseline_summary"]}

    assert len(summary) == len(fleet_scenarios) == 30
    for scenario in fleet_scenarios:
        plans = list(plans_of(load(scenario, FcfsBaseline())).values())
        row = summary[scenario.scenario_id]
        counted = (
            len(plans),
            len(plans),
            sum(1 for plan in plans if plan.on_time),
            sum(1 for plan in plans if plan.charge is not None),
        )
        assert counted == (
            int(row["task_count"]),
            int(row["completed_tasks"]),
            int(row["on_time_tasks"]),
            int(row["charging_sessions"]),
        ), scenario.scenario_id

    # Which makes 80.00% of the 1,200 tasks on time, over 214 charges.
    assert sum(int(row["on_time_tasks"]) for row in summary.values()) == 960
    assert sum(int(row["charging_sessions"]) for row in summary.values()) == 214


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_on_every_scenario_the_plan_is_fixed_once_and_nothing_is_given_back(
    fleet_scenarios: list[SimScenario], scenario_id: str
) -> None:
    scenario = next(one for one in fleet_scenarios if one.scenario_id == scenario_id)
    engine = load(scenario, FcfsBaseline())

    first = engine.step_to()

    by_release = sorted(
        scenario.tasks.values(), key=lambda task: (task.release_min, -task.priority, task.task_id)
    )
    assert [one.task_id for one in first.decisions] == [task.task_id for task in by_release]
    assert all(isinstance(one.outcome, Assignment) for one in first.decisions)
    assert decisions_till_the_end(engine) == []
    assert engine.outcome == COMPLETED
