"""The energy model: what a task and a way cost, SOC against energy in the
battery, and how long charging takes.

The numbers are those of the worked example of the chain document (V01 doing
T018 of S003) and of the sample charging plan of the core module document (V01
charging 69.699 kWh at C02).
"""

from collections.abc import Callable
from dataclasses import replace

import pytest

from portev.domain import (
    Charger,
    DomainError,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    Minutes,
    Percent,
    Task,
    Vehicle,
    VehicleState,
    Window,
    charge_minutes,
    charged_kwh,
    kwh_to_soc,
    leg_energy_kwh,
    soc_to_kwh,
)

type Refuses = Callable[[Callable[[], object], str], None]

CAPACITY = KilowattHours(137.41)


# --- what a way and a task cost -------------------------------------------------------------


def test_a_task_costs_its_loaded_way_and_its_handling(t018: Task) -> None:
    # 0.6659 km at 4.1426 kWh per km, and 3.3291 kWh of handling.
    assert t018.energy_kwh == pytest.approx(6.087, abs=0.001)


def test_the_way_to_a_task_costs_what_the_vehicle_uses_per_kilometre() -> None:
    # 2.0401 km at 2.2726 kWh per km.
    assert leg_energy_kwh(Kilometres(2.0401), KilowattHoursPerKilometre(2.2726)) == pytest.approx(
        4.637, abs=0.001
    )


def test_energy_goes_with_the_distance() -> None:
    rate = KilowattHoursPerKilometre(2.2726)

    assert leg_energy_kwh(Kilometres(10.0), rate) == pytest.approx(
        2 * leg_energy_kwh(Kilometres(5.0), rate)
    )
    assert leg_energy_kwh(Kilometres(0.0), rate) == 0.0


# --- SOC against energy ---------------------------------------------------------------------


def test_fifteen_percent_of_the_battery_is_the_reserve(v01: Vehicle) -> None:
    assert v01.reserve_kwh == pytest.approx(137.41 * 0.15)
    assert v01.reserve_kwh == soc_to_kwh(Percent(15.0), CAPACITY)
    assert v01.target_kwh == pytest.approx(137.41 * 0.80)


def test_the_energy_a_vehicle_starts_with_is_what_its_soc_says(v01: Vehicle) -> None:
    assert v01.soc_kwh_at(Percent(32.651)) == pytest.approx(137.41 * 0.32651)
    assert v01.soc_kwh_at(Percent(0.0)) == 0.0
    assert v01.soc_kwh_at(Percent(100.0)) == CAPACITY


@pytest.mark.parametrize("soc_pct", [0.0, 15.0, 32.651, 50.0, 80.0, 100.0])
def test_soc_and_energy_are_the_same_thing_told_two_ways(v01: Vehicle, soc_pct: float) -> None:
    assert v01.soc_pct_at(v01.soc_kwh_at(Percent(soc_pct))) == pytest.approx(soc_pct)


def test_a_battery_is_full_at_exactly_its_capacity_whatever_its_capacity(v01: Vehicle) -> None:
    # Found by the invariants under numbers of their own choosing. 137.41 happens
    # to survive being multiplied by 100 and divided again; 50.013 comes back a
    # rounding error above itself, which as a level is above 100.
    full = replace(
        v01, battery_capacity_kwh=KilowattHours(50.013), charge_target_pct=Percent(100.0)
    )
    part_full = replace(full.initial_state(), soc_pct=Percent(34.0))

    assert full.soc_kwh_at(Percent(100.0)) == 50.013
    assert full.target_kwh == 50.013
    # So a vehicle is charged up to full, as up to any other level. Not by adding
    # what it takes to what it holds: at a full battery that can come to a
    # rounding error more than the battery holds.
    assert part_full.energy_to_reach(Percent(100.0)) > 0.0
    charged = part_full.charged_to(full.target_kwh, free_at_min=part_full.available_from_min)
    assert charged.soc_pct == 100.0


def test_an_estimate_may_put_the_soc_outside_0_and_100() -> None:
    # It is an answer about what would be, not a state a vehicle is in.
    assert kwh_to_soc(KilowattHours(-5.0), KilowattHours(100.0)) == -5.0
    assert kwh_to_soc(KilowattHours(150.0), KilowattHours(100.0)) == 150.0


def test_a_vehicle_starts_the_shift_where_the_scenario_puts_it(a_state: VehicleState) -> None:
    assert a_state.node_id == "N08"
    assert a_state.available_from_min == 0.0
    assert a_state.soc_kwh == pytest.approx(137.41 * 0.32651)
    assert a_state.reserve_kwh == pytest.approx(137.41 * 0.15)


def test_a_vehicle_may_use_exactly_down_to_its_reserve_and_not_a_bit_more(v01: Vehicle) -> None:
    # A battery of 100 kWh: 30% of it is 30 kWh, and 15% is 15, both exactly.
    state = VehicleState(
        replace(v01, battery_capacity_kwh=100.0), "N08", Percent(30.0), Minutes(0.0)
    )

    assert state.can_use(KilowattHours(15.0))
    assert not state.can_use(KilowattHours(15.000001))
    assert state.can_use(KilowattHours(0.0))
    assert not state.can_use(KilowattHours(30.0))


def test_the_soc_after_spending_is_told_as_it_is(a_state: VehicleState) -> None:
    assert a_state.soc_after_using(KilowattHours(10.724)) == pytest.approx(24.847, abs=0.001)
    assert a_state.soc_after_using(a_state.soc_kwh) == pytest.approx(0.0)
    assert a_state.soc_after_using(KilowattHours(50.0)) < 0.0  # the battery could not pay


def test_a_vehicle_needs_to_charge_at_its_threshold_and_below_it(a_vehicle: Vehicle) -> None:
    def at(soc_pct: float) -> VehicleState:
        return VehicleState(a_vehicle, "N08", Percent(soc_pct), Minutes(0.0))

    assert not at(35.1).needs_charge()
    assert at(35.0).needs_charge()
    assert at(15.0).needs_charge()


def test_what_it_takes_to_charge_up_to_a_soc(a_state: VehicleState) -> None:
    assert a_state.energy_to_reach(Percent(80.0)) == pytest.approx(137.41 * (0.80 - 0.32651))
    assert a_state.energy_to_reach(Percent(32.651)) == pytest.approx(0.0)
    assert a_state.energy_to_reach(Percent(20.0)) == 0.0  # already there


@pytest.mark.parametrize("soc_pct", [-0.1, 100.1])
def test_the_soc_charged_up_to_is_between_0_and_100(
    refuses: Refuses, a_state: VehicleState, soc_pct: float
) -> None:
    refuses(lambda: a_state.energy_to_reach(Percent(soc_pct)), "soc_range")


def test_a_vehicle_after_charging_is_where_it_was_with_more_and_free_later(
    a_state: VehicleState,
) -> None:
    # From 23.745%, 69.699 kWh more: the sample charging plan ends at 74.47%.
    at_charger = VehicleState(a_state.vehicle, "N06", Percent(23.745), Minutes(93.43))
    after = at_charger.charged_to(
        KilowattHours(at_charger.soc_kwh + 69.699), free_at_min=Minutes(163.13)
    )

    assert after.soc_pct == pytest.approx(74.47, abs=0.01)
    assert (after.node_id, after.available_from_min) == ("N06", 163.13)


def test_a_vehicle_is_not_made_free_again_earlier_than_it_was_free(
    refuses: Refuses, a_state: VehicleState
) -> None:
    free_from_100 = VehicleState(a_state.vehicle, "N08", a_state.soc_pct, Minutes(100.0))

    refuses(
        lambda: free_from_100.charged_to(KilowattHours(50.0), free_at_min=Minutes(99.0)),
        "time_goes_forward",
    )


def test_a_battery_is_not_charged_beyond_what_it_holds(
    refuses: Refuses, a_state: VehicleState
) -> None:
    refuses(
        lambda: a_state.charged_to(KilowattHours(137.42), free_at_min=Minutes(10.0)), "soc_range"
    )


def test_a_level_the_battery_holds_already_leaves_the_vehicle_as_it_is(
    a_state: VehicleState,
) -> None:
    # Charging takes nothing out. Asked for a level below its own, the battery
    # stays where it is, to the last digit, and is free again from when it is told.
    for level in (KilowattHours(0.0), a_state.soc_kwh):
        after = a_state.charged_to(level, free_at_min=Minutes(10.0))

        assert after.soc_pct == a_state.soc_pct
        assert after.available_from_min == 10.0


# --- charging is linear ---------------------------------------------------------------------


def test_a_charger_takes_an_hour_for_its_own_power_in_energy(c02: Charger) -> None:
    # 69.699 kWh at 60 kW.
    assert c02.minutes_to_deliver(KilowattHours(69.699)) == pytest.approx(69.699)
    assert c02.minutes_to_deliver(KilowattHours(60.0)) == pytest.approx(60.0)
    assert c02.minutes_to_deliver(KilowattHours(0.0)) == 0.0


def test_twice_the_power_takes_half_the_time_and_no_less() -> None:
    assert charge_minutes(KilowattHours(30.0), Kilowatts(60.0)) == pytest.approx(30.0)
    assert charge_minutes(KilowattHours(30.0), Kilowatts(120.0)) == pytest.approx(15.0)
    assert charge_minutes(KilowattHours(60.0), Kilowatts(120.0)) == pytest.approx(30.0)


@pytest.mark.parametrize("kwh", [0.0, 1.0, 30.5, 69.699, 137.41])
def test_the_time_of_a_charge_and_its_energy_tell_the_same_thing(kwh: float) -> None:
    assert charged_kwh(Kilowatts(60.0), charge_minutes(KilowattHours(kwh), Kilowatts(60.0))) == (
        pytest.approx(kwh)
    )
    assert charge_minutes(charged_kwh(Kilowatts(60.0), Minutes(kwh)), Kilowatts(60.0)) == (
        pytest.approx(kwh)
    )


@pytest.mark.parametrize(("energy_kwh", "power_kw"), [(-1.0, 60.0), (10.0, 0.0), (10.0, -60.0)])
def test_charging_nothing_from_nothing_has_no_length(energy_kwh: float, power_kw: float) -> None:
    with pytest.raises(DomainError, match="no length"):
        charge_minutes(KilowattHours(energy_kwh), Kilowatts(power_kw))


def test_charging_for_a_negative_time_delivers_nothing_to_speak_of() -> None:
    with pytest.raises(DomainError, match="nothing to speak of"):
        charged_kwh(Kilowatts(60.0), Minutes(-1.0))


# --- a charger is there over its minutes ----------------------------------------------------


def test_a_charger_is_there_over_the_minutes_the_scenario_gives_it(c02: Charger) -> None:
    assert c02.window == Window(Minutes(0.0), Minutes(480.0))
    assert c02.power_kw == 60.0
    assert c02.station_id == "S003-ST02"
    assert c02.node_id == "N06"


def test_a_charger_serves_a_session_whole_inside_its_minutes() -> None:
    charger = Charger("C", "ST", "N06", Kilowatts(60.0), Minutes(60.0), Minutes(120.0))

    assert charger.can_serve(Window(Minutes(60.0), Minutes(120.0)))
    assert charger.can_serve(Window(Minutes(90.0), Minutes(100.0)))
    assert charger.can_serve(Window(Minutes(119.0), Minutes(120.0)))
    assert not charger.can_serve(Window(Minutes(59.0), Minutes(100.0)))
    assert not charger.can_serve(Window(Minutes(90.0), Minutes(120.5)))
    assert not charger.can_serve(Window(Minutes(150.0), Minutes(160.0)))
