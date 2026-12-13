"""A vehicle on the road: when it leaves, when a task starts and ends, what all
of it costs, and whether the reserve survives.

The numbers are those of the worked example of the chain document: V01, at N08
with 32.651%, doing T018 (N06 -> N05, released at 70.723) and going on to
charger C02 at N06.
"""

from dataclasses import replace

import pytest

from portev.domain import (
    Charger,
    DomainError,
    Execution,
    InvariantBroken,
    KilowattHours,
    Minutes,
    NoRoute,
    Percent,
    Scenario,
    Task,
    Vehicle,
    VehicleState,
    Window,
    departure_for,
    empty_trip,
    estimate,
)


@pytest.fixture
def done(s003: Scenario, t018: Task, v01: Vehicle) -> Execution:
    """V01 doing T018 straight from where the shift finds it."""
    return estimate(v01.initial_state(), t018, s003.travel)


# --- when a vehicle leaves ------------------------------------------------------------------


def test_a_vehicle_free_early_enough_leaves_so_as_to_arrive_as_the_task_is_released() -> None:
    # Free from the first minute, V01 would be at N06 by 8.651. It leaves at 62.072.
    assert departure_for(Minutes(0.0), Minutes(70.723), Minutes(8.651)) == pytest.approx(62.072)


def test_a_vehicle_that_is_free_late_leaves_as_soon_as_it_is_free() -> None:
    assert departure_for(Minutes(80.0), Minutes(70.723), Minutes(8.651)) == 80.0


def test_a_vehicle_leaves_no_earlier_than_the_shift_starts() -> None:
    assert departure_for(Minutes(0.0), Minutes(5.0), Minutes(8.651)) == 0.0


# --- the worked example ---------------------------------------------------------------------


def test_doing_the_task_costs_what_the_document_says(done: Execution) -> None:
    assert done.empty_distance_km == 2.0401
    # 4.637 to get there, and 6.087 for the task.
    assert done.energy_kwh == pytest.approx(10.724, abs=0.001)
    assert done.soc_before_pct == 32.651
    assert done.soc_after_pct == pytest.approx(24.847, abs=0.001)
    assert done.keeps_reserve


def test_doing_the_task_takes_the_time_the_document_says(done: Execution, t018: Task) -> None:
    assert done.departure_min == pytest.approx(62.072)
    assert done.start_min == pytest.approx(70.723)
    assert done.finish_min == pytest.approx(90.805)
    assert done.start_min == t018.release_min
    assert done.on_time
    assert done.tardiness_min == 0.0


def test_what_the_fixed_baseline_made_of_the_same_task(t018: Task) -> None:
    # It sent V01 to charge first, and the task ended at 98.432.
    assert not t018.is_on_time_at(Minutes(98.432))
    assert t018.tardiness_at(Minutes(98.432)) == pytest.approx(2.359, abs=0.001)


def test_when_the_task_is_done_the_vehicle_is_where_it_left_it(done: Execution) -> None:
    after = done.state_after()

    assert after.vehicle is done.vehicle
    assert (after.node_id, after.available_from_min) == ("N05", done.finish_min)
    assert after.soc_pct == pytest.approx(24.847, abs=0.001)


def test_the_way_on_to_the_charger_costs_what_the_document_says(
    done: Execution, s003: Scenario
) -> None:
    onward = empty_trip(done.state_after(), "N06", s003.travel)

    assert onward.to_node == "N06"
    assert onward.travel_min == 2.625
    assert onward.energy_kwh == pytest.approx(1.513, abs=0.001)
    assert onward.soc_after_pct == pytest.approx(23.745, abs=0.001)
    assert onward.departure_min == done.finish_min
    assert onward.arrival_min == pytest.approx(93.430, abs=0.001)
    assert onward.keeps_reserve


def test_charging_there_ends_as_the_sample_plan_says(
    done: Execution, s003: Scenario, c02: Charger
) -> None:
    there = empty_trip(done.state_after(), "N06", s003.travel).state_after()
    minutes = c02.minutes_to_deliver(KilowattHours(69.699))

    assert minutes == pytest.approx(69.699, abs=0.001)

    charged = there.charged_to(
        KilowattHours(there.soc_kwh + 69.699),
        free_at_min=Minutes(there.available_from_min + minutes),
    )

    assert charged.soc_pct == pytest.approx(74.47, abs=0.01)
    assert charged.available_from_min == pytest.approx(163.13, abs=0.01)
    assert c02.can_serve(Window(there.available_from_min, charged.available_from_min))


# --- time windows ---------------------------------------------------------------------------


def test_a_task_is_never_started_before_it_is_released(
    s003: Scenario, t018: Task, v01: Vehicle
) -> None:
    # Standing at the origin from the first minute, the vehicle could start at
    # 0. It leaves nothing to be done and starts at the release.
    waiting = VehicleState(v01, "N06", Percent(40.0), Minutes(0.0))

    again = estimate(waiting, t018, s003.travel)

    assert again.departure_min == t018.release_min
    assert again.start_min == t018.release_min
    assert again.empty_distance_km == 0.0
    assert again.energy_kwh == t018.energy_kwh


def test_a_vehicle_that_gets_there_late_starts_as_it_gets_there(
    s003: Scenario, t018: Task, v01: Vehicle
) -> None:
    late = estimate(VehicleState(v01, "N08", Percent(32.651), Minutes(80.0)), t018, s003.travel)

    assert late.departure_min == 80.0
    assert late.start_min == pytest.approx(88.651)
    assert late.finish_min == pytest.approx(108.733)
    assert not late.on_time
    assert late.tardiness_min == pytest.approx(12.66, abs=0.001)


def test_the_deadline_itself_is_on_time_and_a_minute_after_it_is_not(t018: Task) -> None:
    assert t018.is_released_at(Minutes(70.723))
    assert not t018.is_released_at(Minutes(70.722))
    assert t018.is_on_time_at(Minutes(96.073))
    assert t018.tardiness_at(Minutes(96.073)) == 0.0
    assert t018.tardiness_at(Minutes(50.0)) == 0.0
    assert not t018.is_on_time_at(Minutes(96.074))
    assert t018.tardiness_at(Minutes(96.074)) == pytest.approx(0.001)


def test_the_shift_is_finished_by_its_last_minute_itself(s003: Scenario, done: Execution) -> None:
    assert s003.shift == Window(Minutes(0.0), Minutes(480.0))
    assert done.finishes_by(s003.shift_length_min)
    assert done.finishes_by(done.finish_min)
    assert not done.finishes_by(Minutes(done.finish_min - 0.001))


# --- going empty to a node ------------------------------------------------------------------


def test_going_empty_a_vehicle_leaves_as_soon_as_it_is_free(
    a_state: VehicleState, s003: Scenario
) -> None:
    trip = empty_trip(a_state, "N06", s003.travel)

    assert (trip.departure_min, trip.arrival_min) == (0.0, 8.651)
    assert trip.travel_min == 8.651
    assert trip.energy_kwh == pytest.approx(4.637, abs=0.001)
    assert trip.soc_after_pct == pytest.approx(32.651 - 4.637 / 137.41 * 100, abs=0.001)
    assert trip.keeps_reserve


def test_a_vehicle_may_hold_back_so_as_to_arrive_on_time(
    a_state: VehicleState, s003: Scenario
) -> None:
    trip = empty_trip(a_state, "N06", s003.travel, leaves_at=Minutes(62.072))

    assert trip.departure_min == 62.072
    assert trip.arrival_min == pytest.approx(70.723)


def test_a_vehicle_cannot_leave_before_it_is_free(s003: Scenario, v01: Vehicle) -> None:
    busy = VehicleState(v01, "N08", Percent(32.651), Minutes(10.0))

    with pytest.raises(DomainError, match="cannot leave at 5"):
        empty_trip(busy, "N06", s003.travel, leaves_at=Minutes(5.0))


def test_nobody_is_sent_somewhere_no_way_leads(
    a_state: VehicleState, s003: Scenario, t018: Task
) -> None:
    with pytest.raises(NoRoute, match="to N99"):
        empty_trip(a_state, "N99", s003.travel)

    with pytest.raises(NoRoute, match="to N99"):
        estimate(a_state, replace(t018, origin_node="N99"), s003.travel)


# --- the reserve ----------------------------------------------------------------------------


def test_whether_the_reserve_survives_is_answered_and_the_numbers_are_told(
    s003: Scenario, t018: Task, v01: Vehicle
) -> None:
    poor = VehicleState(v01, "N08", Percent(18.0), Minutes(0.0))

    again = estimate(poor, t018, s003.travel)

    assert not again.keeps_reserve
    assert again.soc_after_pct == pytest.approx(10.196, abs=0.001)  # below the 15% reserve
    assert again.soc_required_before_pct == pytest.approx(22.8, abs=0.01)
    assert again.soc_required_before_pct > poor.soc_pct


@pytest.mark.parametrize("soc_pct", [15.0, 20.0, 22.0, 23.0, 30.0, 100.0])
def test_the_reserve_survives_when_the_energy_leaves_it(
    s003: Scenario, t018: Task, v01: Vehicle, soc_pct: float
) -> None:
    state = VehicleState(v01, "N08", Percent(soc_pct), Minutes(0.0))

    again = estimate(state, t018, s003.travel)

    assert again.keeps_reserve == state.can_use(again.energy_kwh)
    assert (again.soc_after_pct >= 15.0) == again.keeps_reserve
    assert (soc_pct >= again.soc_required_before_pct) == again.keeps_reserve


def test_a_battery_that_cannot_pay_leaves_no_state_behind(
    s003: Scenario, t018: Task, v01: Vehicle
) -> None:
    again = estimate(VehicleState(v01, "N08", Percent(1.0), Minutes(0.0)), t018, s003.travel)

    assert again.soc_after_pct < 0.0
    with pytest.raises(InvariantBroken) as caught:
        again.state_after()

    assert caught.value.rule == "soc_range"


def test_the_reserve_on_the_way_to_a_node_is_answered_too(s003: Scenario, v01: Vehicle) -> None:
    poor = VehicleState(v01, "N08", Percent(16.0), Minutes(0.0))

    trip = empty_trip(poor, "N06", s003.travel)

    assert not trip.keeps_reserve
    assert trip.soc_after_pct == pytest.approx(12.626, abs=0.001)
    # Below the reserve refuses a plan; a vehicle may still stand there.
    arrived = trip.state_after()

    assert arrived.soc_pct == pytest.approx(12.626, abs=0.001)
    assert not arrived.can_use(KilowattHours(0.0))
