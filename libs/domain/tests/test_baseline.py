"""The kernel against the fixed baseline of the data set.

``baseline_task_results.csv`` is what every policy is compared with. If the
kernel did not compute energy, SOC and time the way the baseline was computed, a
policy built on it would be compared with a number that means something else.
So the kernel is held to all 1,200 rows.

The baseline is not run again here. Each row is taken as a record of what
happened, and the kernel is asked whether it says the same of it.
"""

from collections import defaultdict
from collections.abc import Callable

import pytest

from portev.domain import (
    Kilometres,
    KilowattHours,
    Minutes,
    Percent,
    Scenario,
    VehicleState,
    estimate,
    kwh_to_soc,
    leg_energy_kwh,
    soc_to_kwh,
)

# The file keeps three decimals.
ROUNDED = 0.001
# A SOC after a task is worked out from two rounded numbers.
ROUNDED_TWICE = 0.002
ROWS = 1200
ROWS_WITHOUT_A_CHARGE = 986
ROWS_WITH_A_CHARGE = 214


def history(
    tables: dict[str, list[dict[str, str]]], scenario_id: str
) -> dict[str, list[dict[str, str]]]:
    """The tasks the baseline gave each vehicle of a scenario, in the order it gave them."""
    done: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in tables["baseline_task_results"]:
        if row["scenario_id"] == scenario_id:
            done[row["vehicle_id"]].append(row)
    for tasks in done.values():
        tasks.sort(key=lambda row: float(row["task_start_min"]))
    return done


def test_a_task_done_without_charging_is_reproduced_from_start_to_finish(
    scenario_ids: list[str],
    scenario_of: Callable[[str], Scenario],
    tables: dict[str, list[dict[str, str]]],
) -> None:
    reproduced = 0

    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)
        for vehicle_id, tasks in history(tables, scenario_id).items():
            vehicle = scenario.vehicles[vehicle_id]
            # A vehicle starts where the scenario puts it, free from the first minute.
            node, free = vehicle.initial_node, Minutes(0.0)
            for row in tasks:
                task = scenario.tasks[row["task_id"]]
                if float(row["charge_kwh"]) == 0.0:
                    where = VehicleState(vehicle, node, Percent(float(row["soc_before_pct"])), free)
                    again = estimate(where, task, scenario.travel)
                    said = f"{scenario_id}: {task.task_id} by {vehicle_id}"

                    assert again.empty_distance_km == pytest.approx(
                        float(row["empty_distance_km"]), abs=ROUNDED
                    ), said
                    assert again.soc_after_pct == pytest.approx(
                        float(row["soc_after_pct"]), abs=ROUNDED
                    ), said
                    assert again.start_min == pytest.approx(
                        float(row["task_start_min"]), abs=ROUNDED
                    ), said
                    assert again.finish_min == pytest.approx(
                        float(row["task_finish_min"]), abs=ROUNDED
                    ), said
                    reproduced += 1
                node, free = task.destination_node, Minutes(float(row["task_finish_min"]))

    assert reproduced == ROWS_WITHOUT_A_CHARGE


def test_what_every_task_cost_and_left_is_what_the_kernel_computes(
    scenario_ids: list[str],
    scenario_of: Callable[[str], Scenario],
    tables: dict[str, list[dict[str, str]]],
) -> None:
    looked_at = 0

    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)
        for row in tables["baseline_task_results"]:
            if row["scenario_id"] != scenario_id:
                continue
            task, vehicle = scenario.tasks[row["task_id"]], scenario.vehicles[row["vehicle_id"]]
            capacity = vehicle.battery_capacity_kwh
            said = f"{scenario_id}: {task.task_id}"

            energy = KilowattHours(
                leg_energy_kwh(
                    Kilometres(float(row["empty_distance_km"])), vehicle.empty_kwh_per_km
                )
                + task.energy_kwh
            )
            # The SOC recorded is the one before the vehicle charged for the task.
            with_its_charge = KilowattHours(
                soc_to_kwh(Percent(float(row["soc_before_pct"])), capacity)
                + KilowattHours(float(row["charge_kwh"]))
            )

            assert energy == pytest.approx(float(row["energy_kwh"]), abs=ROUNDED), said
            assert kwh_to_soc(KilowattHours(with_its_charge - energy), capacity) == pytest.approx(
                float(row["soc_after_pct"]), abs=ROUNDED_TWICE
            ), said
            # The baseline never touched the reserve: 0 violations in 1,200 tasks.
            assert with_its_charge - energy >= vehicle.reserve_kwh, said
            looked_at += 1

    assert looked_at == ROWS


def test_every_task_of_the_baseline_keeps_the_time_rules(
    scenario_ids: list[str],
    scenario_of: Callable[[str], Scenario],
    tables: dict[str, list[dict[str, str]]],
) -> None:
    looked_at = 0

    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)
        for row in tables["baseline_task_results"]:
            if row["scenario_id"] != scenario_id:
                continue
            task = scenario.tasks[row["task_id"]]
            start, finish = float(row["task_start_min"]), float(row["task_finish_min"])
            said = f"{scenario_id}: {task.task_id}"

            assert finish == pytest.approx(
                start + task.loaded_travel_min + task.handling_min, abs=1.5 * ROUNDED
            ), said
            assert task.is_released_at(Minutes(start)), said
            assert task.is_on_time_at(Minutes(finish)) == (row["on_time"] == "1"), said
            assert task.tardiness_at(Minutes(finish)) == pytest.approx(
                float(row["tardiness_min"]), abs=1.5 * ROUNDED
            ), said
            # All of them were completed, and within the shift.
            assert row["status"] == "completed", said
            assert finish <= scenario.shift_length_min, said
            looked_at += 1

    assert looked_at == ROWS


def test_the_empty_way_of_a_task_charged_for_is_the_way_there_and_the_way_on(
    scenario_ids: list[str],
    scenario_of: Callable[[str], Scenario],
    tables: dict[str, list[dict[str, str]]],
) -> None:
    looked_at = 0

    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)
        for vehicle_id, tasks in history(tables, scenario_id).items():
            node = scenario.vehicles[vehicle_id].initial_node
            for row in tasks:
                task = scenario.tasks[row["task_id"]]
                if float(row["charge_kwh"]) > 0.0:
                    charger = scenario.chargers[row["charger_id"]]
                    to_charger = scenario.travel.empty(node, charger.node_id).distance_km
                    on_to_task = scenario.travel.empty(
                        charger.node_id, task.origin_node
                    ).distance_km
                    said = f"{scenario_id}: {task.task_id}"

                    # The baseline keeps each way to four decimals before it adds them.
                    assert round(to_charger, 4) + round(on_to_task, 4) == pytest.approx(
                        float(row["empty_distance_km"]), abs=ROUNDED
                    ), said
                    looked_at += 1
                node = task.destination_node

    assert looked_at == ROWS_WITH_A_CHARGE


def test_what_the_documents_report_of_the_baseline_is_what_the_kernel_adds_up(
    scenario_ids: list[str],
    scenario_of: Callable[[str], Scenario],
    tables: dict[str, list[dict[str, str]]],
) -> None:
    on_time, sessions, looked_at = 0, 0, 0
    tardiness, energy = Minutes(0.0), KilowattHours(0.0)

    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)
        for row in tables["baseline_task_results"]:
            if row["scenario_id"] != scenario_id:
                continue
            task, vehicle = scenario.tasks[row["task_id"]], scenario.vehicles[row["vehicle_id"]]
            finish = Minutes(float(row["task_finish_min"]))

            on_time += task.is_on_time_at(finish)
            tardiness = Minutes(tardiness + task.tardiness_at(finish))
            energy = KilowattHours(
                energy
                + leg_energy_kwh(
                    Kilometres(float(row["empty_distance_km"])), vehicle.empty_kwh_per_km
                )
                + task.energy_kwh
            )
            sessions += float(row["charge_kwh"]) > 0.0
            looked_at += 1

    assert looked_at == ROWS
    # The baseline document, section 6.3: 80.00% on time, 5.611 minutes late on
    # average, 14.169 kWh per task, 214 charging sessions.
    assert 100 * on_time / ROWS == pytest.approx(80.0)
    assert tardiness / ROWS == pytest.approx(5.611, abs=ROUNDED)
    assert energy / ROWS == pytest.approx(14.169, abs=ROUNDED)
    assert sessions == 214
