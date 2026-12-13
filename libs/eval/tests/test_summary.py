"""The KPI of a run: each measure worked out by hand, and written as the contract has it.

The sessions and the tasks are made by hand where a measure is theirs alone,
and come off a run on the yard of ``tests.support.yard`` where the KPI of a
whole run are gone through.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from portev.contracts import KpiSummary as Written
from portev.dispatch import FcfsBaseline
from portev.domain import Kilometres, KilowattHours, Kilowatts, Minutes, Percent, Window
from portev.eval import (
    AS_THE_DATA_SET_WRITES_IT,
    DONE,
    DONE_AFTER_SHIFT,
    LEFT_ALONE,
    ChargeSession,
    Evaluation,
    KpiSummary,
    QualityHandling,
    TaskResult,
    WhatCameOfIt,
    cost_of,
    evaluate,
    handled_as_expected,
    interpolated,
    nearest_rank,
    peak_power,
    summarise,
    the_tardiness_of,
)
from portev.sim import SimScenario, TariffPeriod, TariffType
from tests.support.fleet_run import load, played_out
from tests.support.yard import a_task, a_vehicle, yard

SHIFT = Minutes(480.0)


def a_session(
    start_min: float,
    end_min: float | None,
    energy_kwh: float,
    *,
    vehicle_id: str = "V0",
    charger_id: str = "C0",
    wait_min: float = 0.0,
    power_kw: float = 60.0,
) -> ChargeSession:
    """A charge that was plugged in at `start_min`; open when `end_min` is none."""
    return ChargeSession(
        session_id=f"CS{start_min}",
        vehicle_id=vehicle_id,
        charger_id=charger_id,
        arrive_min=Minutes(start_min - wait_min),
        start_min=Minutes(start_min),
        end_min=None if end_min is None else Minutes(end_min),
        wait_min=Minutes(wait_min),
        energy_kwh=KilowattHours(energy_kwh),
        soc_before_pct=Percent(20.0),
        soc_after_pct=Percent(80.0),
        power_kw=Kilowatts(power_kw),
        ended_with=None if end_min is None else "target_reached",
        task_id="T0",
    )


def a_result(
    task_id: str,
    *,
    status: str = DONE,
    deadline_min: float = 100.0,
    tardiness_min: float | None = 0.0,
    on_time: bool = True,
    energy_kwh: float = 5.0,
    reserve_kept: bool = True,
) -> TaskResult:
    """A task of the yard as it came out; done on time unless said otherwise."""
    done = status != LEFT_ALONE
    return TaskResult(
        scenario_id="YARD",
        task_id=task_id,
        status=status,
        vehicle_id="V1" if done else None,
        release_min=Minutes(0.0),
        deadline_min=Minutes(deadline_min),
        task_start_min=Minutes(10.0) if done else None,
        task_finish_min=Minutes(22.5 + (tardiness_min or 0.0)) if done else None,
        tardiness_min=Minutes(tardiness_min) if done and tardiness_min is not None else None,
        on_time=on_time,
        charger_id=None,
        charge_wait_min=Minutes(0.0),
        charge_kwh=KilowattHours(0.0),
        soc_before_pct=Percent(60.0) if done else None,
        soc_after_pct=Percent(55.0) if done else None,
        energy_kwh=KilowattHours(energy_kwh),
        empty_distance_km=Kilometres(1.0 if done else 0.0),
        reserve_kept=reserve_kept,
    )


def a_period(start_min: float, end_min: float, price: float, kind: TariffType) -> TariffPeriod:
    return TariffPeriod(Window(Minutes(start_min), Minutes(end_min)), price, kind)


# --- percentiles -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "share", "expected"),
    [
        (list(range(1, 41)), 0.9, 36),
        ([40, 10, 30, 20], 0.9, 40),
        ([1.0, 2.0, 3.0, 4.0], 0.5, 2.0),
        ([1.0, 2.0, 3.0, 4.0], 0.25, 1.0),
        ([3.5, 2.5], 1.0, 3.5),
        ([7.0], 0.9, 7.0),
        # 0.07 of 100 is 7.000000000000001 to the machine, and is still the seventh.
        (list(range(1, 101)), 0.07, 7),
    ],
)
def test_a_percentile_by_nearest_rank_is_the_one_that_has_its_share_up_to_it(
    values: list[float], share: float, expected: float
) -> None:
    assert nearest_rank(values, share) == expected


@pytest.mark.parametrize("share", [0.0, -0.5, 1.5])
def test_a_percentile_by_nearest_rank_is_taken_within_the_values(share: float) -> None:
    with pytest.raises(ValueError) as caught:
        nearest_rank([1.0], share)

    assert str(caught.value) == (
        f"a percentile is taken at a share of the values from 0 to 1, not {share}"
    )


def test_a_percentile_by_nearest_rank_of_nothing_is_not_a_number() -> None:
    with pytest.raises(ValueError) as caught:
        nearest_rank([], 0.9)

    assert str(caught.value) == "the percentile of nothing is not a number"


@pytest.mark.parametrize(
    ("values", "share", "expected"),
    [
        ([1.0, 2.0, 3.0, 4.0], 0.5, 2.5),
        ([1.0, 2.0, 3.0, 4.0], 0.25, 1.75),
        ([4.0, 1.0, 3.0, 2.0], 0.5, 2.5),
        ([1.0, 2.0, 3.0, 4.0], 0.0, 1.0),
        ([1.0, 2.0, 3.0, 4.0], 1.0, 4.0),
        ([10.0, 20.0, 30.0, 100.0], 0.95, 89.5),
        ([7.0], 0.95, 7.0),
    ],
)
def test_an_interpolated_percentile_joins_the_values_by_a_straight_line(
    values: list[float], share: float, expected: float
) -> None:
    assert interpolated(values, share) == pytest.approx(expected)


@pytest.mark.parametrize("share", [-0.1, 1.1])
def test_an_interpolated_percentile_is_taken_within_the_values(share: float) -> None:
    with pytest.raises(ValueError) as caught:
        interpolated([1.0], share)

    assert str(caught.value) == (
        f"a percentile is taken at a share of the values from 0 to 1, not {share}"
    )


def test_an_interpolated_percentile_of_nothing_is_not_a_number() -> None:
    with pytest.raises(ValueError) as caught:
        interpolated([], 0.5)

    assert str(caught.value) == "the percentile of nothing is not a number"


# --- what a charge cost, and how much was drawn at once ------------------------------------------


def test_a_charge_costs_what_it_took_in_each_tariff_period() -> None:
    # 60 kilowatt hours over 60 minutes, a kilowatt hour a minute: 20 in the valley at 0.3,
    # 40 in the flat at 0.6.
    tariff = (
        a_period(0.0, 30.0, 0.3, TariffType.VALLEY),
        a_period(30.0, 120.0, 0.6, TariffType.FLAT),
    )

    assert cost_of(a_session(10.0, 70.0, 60.0), tariff) == pytest.approx(30.0)
    # The energy is taken to come evenly: 25 kilowatt hours over ten minutes is 10 in the
    # first four and 15 in the last six.
    split = (a_period(0.0, 4.0, 1.0, TariffType.VALLEY), a_period(4.0, 10.0, 2.0, TariffType.PEAK))
    assert cost_of(a_session(0.0, 10.0, 25.0), split) == pytest.approx(40.0)


@pytest.mark.parametrize(
    ("session", "tariff"),
    [
        (a_session(200.0, 210.0, 10.0), (a_period(0.0, 100.0, 1.0, TariffType.FLAT),)),
        (a_session(0.0, 60.0, 60.0), ()),
        (a_session(0.0, None, 0.0), (a_period(0.0, 480.0, 1.0, TariffType.FLAT),)),
        (a_session(5.0, 5.0, 0.0), (a_period(0.0, 480.0, 1.0, TariffType.FLAT),)),
    ],
)
def test_a_charge_outside_every_period_or_not_over_yet_costs_nothing(
    session: ChargeSession, tariff: tuple[TariffPeriod, ...]
) -> None:
    assert cost_of(session, tariff) == 0.0


def test_the_peak_power_is_the_most_the_chargers_drew_at_once() -> None:
    assert peak_power([]) == 0.0
    assert peak_power([a_session(0.0, None, 0.0)]) == 60.0
    # Two at once from the minute the second is plugged in.
    assert peak_power([a_session(0.0, 60.0, 60.0), a_session(30.0, 90.0, 60.0)]) == 120.0
    # One as the other is unplugged is not two at once.
    assert peak_power([a_session(0.0, 60.0, 60.0), a_session(60.0, 120.0, 60.0)]) == 60.0
    # A charger of another power is had at its own.
    weaker = a_session(15.0, 30.0, 7.5, charger_id="C1", power_kw=30.0)
    assert peak_power([a_session(0.0, 10.0, 60.0), a_session(5.0, 20.0, 60.0), weaker]) == 120.0
    assert peak_power([a_session(0.0, 60.0, 60.0), weaker]) == 90.0


# --- the data quality cases planted ------------------------------------------------------------


@pytest.mark.parametrize(
    ("quality", "expected"),
    [
        (None, 100.0),
        (QualityHandling(0, 0), 100.0),
        (QualityHandling(4, 4), 100.0),
        (QualityHandling(3, 4), 75.0),
        (QualityHandling(0, 4), 0.0),
    ],
)
def test_the_quality_cases_planted_are_handled_as_a_share_of_them(
    quality: QualityHandling | None, expected: float
) -> None:
    assert handled_as_expected(quality) == expected


@pytest.mark.parametrize(
    "quality", [QualityHandling(5, 4), QualityHandling(-1, 2), QualityHandling(1, -2)]
)
def test_more_cases_handled_than_planted_is_no_share(quality: QualityHandling) -> None:
    with pytest.raises(ValueError) as caught:
        handled_as_expected(quality)

    assert str(caught.value) == (
        f"{quality.handled} of {quality.planted} cases handled is not a share of them"
    )


# --- how late a task is ------------------------------------------------------------------------


def test_a_task_is_as_late_as_its_result_is_written_and_one_not_done_as_the_shift_is_long() -> None:
    late = a_result("T0", tardiness_min=7.123456789, on_time=False)
    assert the_tardiness_of(late, SHIFT) == 7.123

    # Counted as finishing with the shift: 80 minutes late for a task due at 400.
    assert the_tardiness_of(a_result("T1", status=LEFT_ALONE, deadline_min=400.0), SHIFT) == 80.0
    assert the_tardiness_of(a_result("T2", status=LEFT_ALONE, deadline_min=600.0), SHIFT) == 0.0


# --- the KPI of a run, measure by measure --------------------------------------------------------


def the_yard() -> SimScenario:
    """Two vehicles low at either end, a task at the other end for each: both charge first.

    V0 is charged where it stands at C0 from 0 to 60; V2 goes one hop to C2 and is
    charged from 2 to 54. Each task takes 3 kilowatt hours, and 6 of driving to it.
    """
    return yard(
        (a_task("T0", "N0", "N1"), a_task("T1", "N3", "N2")),
        vehicles=(a_vehicle("V0", "N0", 20.0), a_vehicle("V2", "N3", 30.0)),
    )


def the_run(scenario: SimScenario, **options: Any) -> Evaluation:
    """The run of the fixed baseline on `scenario`, evaluated."""
    events = played_out(load(scenario, FcfsBaseline(), seed=scenario.seed))
    return evaluate(
        scenario, events, run_id="RUN-1", policy="fcfs_baseline", seed=scenario.seed, **options
    )


def test_every_measure_of_a_run_on_the_yard() -> None:
    came = the_run(the_yard())

    assert replace(came.summary, vehicle_utilization_pct=0.0) == KpiSummary(
        run_id="RUN-1",
        scenario_id="YARD",
        load_regime="normal",
        policy="fcfs_baseline",
        seed=1,
        task_count=2,
        completed_tasks=2,
        completion_rate_pct=100.0,
        on_time_tasks=2,
        on_time_completion_rate_pct=100.0,
        mean_tardiness_min=0.0,
        p90_tardiness_min=0.0,
        charging_sessions=2,
        mean_charge_wait_min_per_session=0.0,
        total_charge_queue_min=0.0,
        total_energy_used_kwh=18.0,
        energy_per_completed_task_kwh=9.0,
        total_charge_delivered_kwh=112.0,
        reserve_violations=0,
        unassigned_tasks=0,
        energy_cost=0.0,
        peak_charge_power_kw=120.0,
        vehicle_utilization_pct=0.0,
        replan_latency_p50_ms=None,
        replan_latency_p95_ms=None,
        replan_latency_max_ms=None,
        quality_handling_rate_pct=100.0,
    )
    # Six minutes driving to T1 and twelve and a half on it; four and twelve and a half for
    # T0. Thirty-five of the 960 minutes the two vehicles were available.
    assert came.summary.vehicle_utilization_pct == pytest.approx(35.0 / 960.0 * 100.0)
    # The yard has no tariff: the charging cost nothing.
    assert the_yard().tariff == ()


def test_the_latency_of_replanning_and_the_quality_cases_are_what_the_runner_measured() -> None:
    came = the_run(
        the_yard(),
        replan_latency_ms=[10.0, 20.0, 30.0, 100.0],
        quality=QualityHandling(3, 4),
    )

    summary = came.summary
    assert summary.replan_latency_p50_ms == 25.0
    assert summary.replan_latency_p95_ms == pytest.approx(89.5)
    assert summary.replan_latency_max_ms == 100.0
    assert summary.quality_handling_rate_pct == 75.0


def test_what_the_charging_cost_under_a_tariff() -> None:
    # A kilowatt hour a minute: 30 of V0's 60 minutes fall in the valley at 0.3 and 30 in the
    # flat at 0.9; 28 of V2's 52 in the valley and 24 in the flat.
    tariff = (
        a_period(0.0, 30.0, 0.3, TariffType.VALLEY),
        a_period(30.0, 480.0, 0.9, TariffType.FLAT),
    )

    came = the_run(replace(the_yard(), tariff=tariff))

    assert came.summary.energy_cost == pytest.approx(66.0)


def test_of_tasks_done_late_left_alone_and_done_after_the_shift() -> None:
    tasks = (
        a_result("A"),
        a_result("B", tardiness_min=12.3456789, on_time=False, energy_kwh=6.0),
        # Done on paper after the shift, under its reserve: its energy is the shift's, and it
        # is none of the energy a completed task took.
        a_result(
            "C",
            status=DONE_AFTER_SHIFT,
            tardiness_min=30.0,
            on_time=False,
            energy_kwh=7.0,
            reserve_kept=False,
        ),
        # Due at 400 and never done: 80 minutes late.
        a_result("D", status=LEFT_ALONE, deadline_min=400.0, energy_kwh=4.0),
    )
    came_of = WhatCameOfIt(
        tasks=tasks,
        sessions=(
            a_session(2.0, 68.0, 62.0, wait_min=4.0),
            a_session(6.0, 62.0, 56.0, vehicle_id="V2", charger_id="C2"),
        ),
        uncarried_kwh=KilowattHours(1.0),
        working_min=Minutes(35.0),
    )

    summary = summarise(the_yard(), came_of, run_id="RUN-1", policy="fcfs_baseline", seed=1)

    assert (summary.task_count, summary.completed_tasks, summary.completion_rate_pct) == (
        4,
        2,
        50.0,
    )
    assert (summary.on_time_tasks, summary.on_time_completion_rate_pct) == (1, 25.0)
    # Over all four tasks, each as late as its result is written to three decimals.
    assert summary.mean_tardiness_min == pytest.approx((0.0 + 12.346 + 30.0 + 80.0) / 4.0)
    assert summary.p90_tardiness_min == 80.0
    assert (summary.charging_sessions, summary.mean_charge_wait_min_per_session) == (2, 2.0)
    assert summary.total_charge_queue_min == 4.0
    assert summary.total_energy_used_kwh == 19.0
    assert summary.energy_per_completed_task_kwh == 5.5
    assert summary.total_charge_delivered_kwh == 118.0
    assert summary.reserve_violations == 1
    assert summary.unassigned_tasks == 1
    assert summary.peak_charge_power_kw == 120.0
    assert summary.vehicle_utilization_pct == pytest.approx(35.0 / 960.0 * 100.0)


def test_a_run_with_no_task_and_no_vehicle_to_work_them_has_no_rate_to_figure() -> None:
    empty = WhatCameOfIt((), (), KilowattHours(0.0), Minutes(0.0))

    summary = summarise(yard(()), empty, run_id="RUN-1", policy="fcfs_baseline", seed=1)

    assert (summary.task_count, summary.completed_tasks, summary.completion_rate_pct) == (0, 0, 0.0)
    assert (summary.mean_tardiness_min, summary.p90_tardiness_min) == (0.0, 0.0)
    assert summary.vehicle_utilization_pct == 0.0

    # With vehicles but nothing to do, the utilization is zero over vehicles that were there.
    idle = summarise(the_yard(), empty, run_id="RUN-1", policy="fcfs_baseline", seed=1)
    assert idle.vehicle_utilization_pct == 0.0
    assert idle.charging_sessions == 0


def test_a_vehicle_cannot_have_worked_more_than_the_shift_had() -> None:
    came_of = WhatCameOfIt((), (), KilowattHours(0.0), Minutes(961.0))

    summary = summarise(the_yard(), came_of, run_id="RUN-1", policy="fcfs_baseline", seed=1)

    assert summary.vehicle_utilization_pct == 100.0


# --- as the contract writes it -------------------------------------------------------------------


def test_the_summary_is_written_as_the_contract_has_it() -> None:
    came = the_run(
        the_yard(), replan_latency_ms=[10.0, 20.0, 30.0, 100.0], quality=QualityHandling(3, 4)
    )

    written = came.summary.to_json()

    assert set(written) == set(Written.model_fields)
    latencies = written["replan_latency_ms"]
    assert isinstance(latencies, dict)
    assert latencies["p50"] == 25.0 and latencies["max"] == 100.0
    assert latencies["p95"] == pytest.approx(89.5)
    assert (written["run_id"], written["scenario_id"], written["policy"]) == (
        "RUN-1",
        "YARD",
        "fcfs_baseline",
    )
    # The contract checks it.
    assert Written.model_validate(written).task_count == 2


def test_the_measures_the_data_set_has_are_written_under_its_names_and_to_its_decimals() -> None:
    came = the_run(the_yard())
    summary = replace(came.summary, mean_tardiness_min=1.2345678, total_energy_used_kwh=18.9876543)

    written = summary.as_the_data_set_writes_it()

    assert list(written) == [column for column, _ in AS_THE_DATA_SET_WRITES_IT.values()]
    assert len(written) == 14
    assert written["mean_tardiness_min_all_completed"] == 1.235
    assert written["total_energy_used_kwh"] == 18.988
    assert written["energy_per_completed_task_kwh"] == 9.0
    assert (written["task_count"], written["charging_sessions"], written["reserve_violations"]) == (
        2,
        2,
        0,
    )
    # Nothing the data set has no column for.
    assert not {"unassigned_tasks", "energy_cost", "vehicle_utilization_pct"} & set(written)


def test_a_task_and_a_charge_are_written_as_the_contract_has_them() -> None:
    task = replace(
        a_result("T0", tardiness_min=1.23456789, on_time=False),
        task_finish_min=Minutes(23.73456789),
        energy_kwh=KilowattHours(5.432198765),
        empty_distance_km=Kilometres(1.23456789),
    )

    written = task.to_json()

    assert written == {
        "scenario_id": "YARD",
        "task_id": "T0",
        "status": "completed",
        "vehicle_id": "V1",
        "release_min": 0.0,
        "deadline_min": 100.0,
        "task_start_min": 10.0,
        "task_finish_min": 23.735,
        "tardiness_min": 1.235,
        "on_time": False,
        "charger_id": None,
        "charge_wait_min": 0.0,
        "charge_kwh": 0.0,
        "soc_before_pct": 60.0,
        "soc_after_pct": 55.0,
        "energy_kwh": 5.432,
        "empty_distance_km": 1.2346,
    }

    (session, *others) = the_run(the_yard()).sessions
    assert len(others) == 1
    assert session.to_json() == {
        "session_id": "CS1",
        "vehicle_id": "V0",
        "charger_id": "C0",
        "arrive_min": 0.0,
        "start_min": 0.0,
        "end_min": 60.0,
        "wait_min": 0.0,
        "energy_kwh": 60.0,
        "soc_before_pct": 20.0,
        "soc_after_pct": 80.0,
        "power_kw": 60.0,
        "ended_with": "target_reached",
        "task_id": "T1",
    }
