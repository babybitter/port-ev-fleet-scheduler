"""What an entity refuses, and that it refuses it by the name of the rule.

Every rule an entity keeps has a test that breaks it. The names are those the
same rules have on the tables of the database, so that a refusal of the kernel
and a refusal of the database can be spoken of by one name.
"""

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import pytest

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    EdgeDirection,
    Kilometres,
    Leg,
    Minutes,
    Node,
    NoRoute,
    Percent,
    Task,
    TravelLeg,
    TravelMatrix,
    Vehicle,
    VehicleState,
    Window,
    ZoneType,
)

type Refuses = Callable[[Callable[[], object], str], None]

NAN = float("nan")
INF = float("inf")

ROAD = dict[str, Any](
    edge_id="S003-E01",
    from_node="N00",
    to_node="N01",
    distance_km=0.6845,
    travel_min_empty=2.804,
    traffic_factor=1.0842,
    direction=EdgeDirection.BIDIRECTIONAL,
)
PLACE = dict[str, Any](
    node_id="N06", grid_row=1, grid_col=2, x_km=1.3, y_km=0.75, zone_type=ZoneType.TRANSFER
)
LEG = dict[str, Any](
    from_node="N08",
    to_node="N06",
    empty_distance_km=2.0401,
    empty_travel_min=8.651,
    loaded_distance_km=2.0401,
    loaded_travel_min=9.689,
)
CHARGING = dict[str, Any](
    charger_id="S003-C02",
    station_id="S003-ST02",
    node_id="N06",
    power_kw=60.0,
    available_from_min=0.0,
    available_to_min=480.0,
)
STATION = dict[str, Any](station_id="S003-ST02", node_id="N06", max_power_kw=60.0)


def with_(base: dict[str, Any], field: str, value: Any) -> dict[str, Any]:
    return {**base, field: value}


# --- a task ---------------------------------------------------------------------------------


def test_a_task_that_keeps_its_rules_is_made(a_task: Task) -> None:
    assert a_task.task_id == "S003-T018"


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("task_id", "", "id_not_blank"),
        ("task_id", "  ", "id_not_blank"),
        ("origin_node", "", "id_not_blank"),
        ("destination_node", "", "id_not_blank"),
        ("release_min", -0.1, "time_window"),
        ("deadline_min", 70.723, "time_window"),
        ("deadline_min", 12.0, "time_window"),
        ("deadline_min", NAN, "time_window"),
        ("priority", 0, "priority"),
        ("priority", 4, "priority"),
        ("loaded_distance_km", -0.1, "measures_non_negative"),
        ("loaded_travel_min", -1.0, "measures_non_negative"),
        ("handling_min", -1.0, "measures_non_negative"),
        ("loaded_kwh_per_km", -0.1, "measures_non_negative"),
        ("handling_energy_kwh", -0.1, "measures_non_negative"),
        ("handling_energy_kwh", INF, "measures_non_negative"),
        ("handling_min", NAN, "measures_non_negative"),
    ],
)
def test_a_task_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, a_task: Task, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: Task(**with_(asdict(a_task), field, value)), rule)


def test_a_task_goes_from_one_node_to_another(refuses: Refuses, a_task: Task) -> None:
    refuses(lambda: Task(**with_(asdict(a_task), "destination_node", "N06")), "endpoints_differ")


@pytest.mark.parametrize(
    ("deadline", "release"), [(96.073, 70.723), (70.724, 70.723), (0.001, 0.0)]
)
def test_a_task_is_due_any_time_after_it_is_released(
    a_task: Task, deadline: float, release: float
) -> None:
    Task(**{**asdict(a_task), "deadline_min": deadline, "release_min": release})


# --- a vehicle and its state ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("vehicle_id", "", "id_not_blank"),
        ("initial_node", " ", "id_not_blank"),
        ("battery_capacity_kwh", 0.0, "capacity_positive"),
        ("battery_capacity_kwh", -1.0, "capacity_positive"),
        ("battery_capacity_kwh", INF, "capacity_positive"),
        ("initial_soc_pct", -0.1, "soc_range"),
        ("initial_soc_pct", 100.1, "soc_range"),
        ("initial_soc_pct", NAN, "soc_range"),
        ("reserve_soc_pct", -1.0, "soc_range"),
        ("charge_threshold_pct", 101.0, "soc_range"),
        ("charge_target_pct", -1.0, "soc_range"),
        ("reserve_soc_pct", 35.1, "soc_order"),
        ("charge_threshold_pct", 80.1, "soc_order"),
        ("empty_kwh_per_km", -0.1, "consumption_non_negative"),
    ],
)
def test_a_vehicle_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, a_vehicle: Vehicle, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: Vehicle(**with_(asdict(a_vehicle), field, value)), rule)


def test_the_reserve_may_come_up_to_the_threshold(a_vehicle: Vehicle) -> None:
    Vehicle(**with_(asdict(a_vehicle), "reserve_soc_pct", 35.0))


@pytest.mark.parametrize("soc_pct", [-0.1, 100.1, NAN])
def test_a_vehicle_is_never_in_a_state_outside_0_and_100_percent(
    refuses: Refuses, a_vehicle: Vehicle, soc_pct: float
) -> None:
    refuses(lambda: VehicleState(a_vehicle, "N08", Percent(soc_pct), Minutes(0.0)), "soc_range")


def test_a_vehicle_is_never_free_before_the_shift_starts(
    refuses: Refuses, a_vehicle: Vehicle
) -> None:
    refuses(
        lambda: VehicleState(a_vehicle, "N08", Percent(32.651), Minutes(-0.1)),
        "times_non_negative",
    )


def test_a_vehicle_always_stands_somewhere(refuses: Refuses, a_vehicle: Vehicle) -> None:
    refuses(lambda: VehicleState(a_vehicle, "", Percent(32.651), Minutes(0.0)), "id_not_blank")


# --- a charger and its station --------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("charger_id", "", "id_not_blank"),
        ("station_id", "", "id_not_blank"),
        ("node_id", " ", "id_not_blank"),
        ("power_kw", 0.0, "power_positive"),
        ("power_kw", -60.0, "power_positive"),
        ("power_kw", INF, "power_positive"),
        ("available_from_min", -0.1, "window"),
        ("available_to_min", 0.0, "window"),
        ("available_to_min", -1.0, "window"),
        ("available_to_min", NAN, "window"),
    ],
)
def test_a_charger_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: Charger(**with_(CHARGING, field, value)), rule)


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("station_id", "", "id_not_blank"),
        ("node_id", "", "id_not_blank"),
        ("max_power_kw", 0.0, "power_positive"),
        ("max_power_kw", NAN, "power_positive"),
    ],
)
def test_a_station_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: ChargingStation(**with_(STATION, field, value)), rule)


# --- the network ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("node_id", "", "id_not_blank"),
        ("grid_row", -1, "grid_position"),
        ("grid_col", -1, "grid_position"),
        ("x_km", -0.1, "position"),
        ("y_km", -0.1, "position"),
        ("y_km", INF, "position"),
    ],
)
def test_a_node_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: Node(**with_(PLACE, field, value)), rule)


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("edge_id", "", "id_not_blank"),
        ("from_node", "", "id_not_blank"),
        ("to_node", "", "id_not_blank"),
        ("to_node", "N00", "endpoints_differ"),
        ("distance_km", -0.1, "measures_non_negative"),
        ("travel_min_empty", -1.0, "measures_non_negative"),
        ("travel_min_empty", NAN, "measures_non_negative"),
        ("traffic_factor", 0.0, "traffic_factor_positive"),
        ("traffic_factor", -1.0, "traffic_factor_positive"),
        ("traffic_factor", INF, "traffic_factor_positive"),
    ],
)
def test_an_edge_that_breaks_a_rule_is_refused_by_name(
    refuses: Refuses, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: Edge(**with_(ROAD, field, value)), rule)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("empty_distance_km", -0.1),
        ("empty_travel_min", -1.0),
        ("loaded_distance_km", -0.1),
        ("loaded_travel_min", -1.0),
        ("loaded_travel_min", INF),
    ],
)
def test_a_leg_has_no_negative_distance_nor_time(
    refuses: Refuses, field: str, value: float
) -> None:
    refuses(lambda: TravelLeg(**with_(LEG, field, value)), "measures_non_negative")


@pytest.mark.parametrize(("field", "value"), [("from_node", ""), ("to_node", " ")])
def test_a_leg_is_between_two_nodes(refuses: Refuses, field: str, value: str) -> None:
    refuses(lambda: TravelLeg(**with_(LEG, field, value)), "id_not_blank")


@pytest.mark.parametrize("value", [-0.1, INF, NAN])
def test_the_distance_of_a_leg_is_0_or_more(refuses: Refuses, value: float) -> None:
    refuses(lambda: Leg(Kilometres(value), Minutes(1.0)), "measures_non_negative")


def test_the_time_of_a_leg_is_0_or_more(refuses: Refuses) -> None:
    refuses(lambda: Leg(Kilometres(1.0), Minutes(-1.0)), "measures_non_negative")
    Leg(Kilometres(0.0), Minutes(0.0))  # a node to itself is nowhere to go


def test_a_leg_that_costs_nothing_may_go_from_a_node_to_itself() -> None:
    nowhere = TravelLeg("N06", "N06", Kilometres(0.0), Minutes(0.0), Kilometres(0.0), Minutes(0.0))

    assert nowhere.is_nowhere
    assert TravelMatrix([nowhere]).empty("N06", "N06") == Leg(Kilometres(0.0), Minutes(0.0))


def test_a_leg_from_a_node_to_itself_costs_nothing(refuses: Refuses) -> None:
    refuses(
        lambda: TravelMatrix(
            [TravelLeg("N06", "N06", Kilometres(1.0), Minutes(1.0), Kilometres(1.0), Minutes(1.0))]
        ),
        "self_leg_is_zero",
    )


def test_the_same_leg_is_not_known_twice(refuses: Refuses) -> None:
    leg = TravelLeg(**LEG)

    refuses(lambda: TravelMatrix([leg, leg]), "primary-key")


def test_the_way_between_two_nodes_is_empty_and_loaded() -> None:
    travel = TravelMatrix([TravelLeg(**LEG)])

    assert travel.empty("N08", "N06") == Leg(Kilometres(2.0401), Minutes(8.651))
    assert travel.loaded("N08", "N06") == Leg(Kilometres(2.0401), Minutes(9.689))
    assert travel.leg("N08", "N06") == TravelLeg(**LEG)
    assert len(travel) == 1
    assert ("N08", "N06") in travel
    assert ("N06", "N08") not in travel


def test_a_way_nobody_knows_is_refused_and_is_a_lookup_failure() -> None:
    with pytest.raises(NoRoute, match="from N06 to N08") as caught:
        TravelMatrix([]).empty("N06", "N08")

    assert isinstance(caught.value, LookupError)


def test_what_is_missing_between_nodes_is_named() -> None:
    # Known: N08 to N06, and N06 to itself.
    nowhere = TravelLeg("N06", "N06", Kilometres(0.0), Minutes(0.0), Kilometres(0.0), Minutes(0.0))
    travel = TravelMatrix([TravelLeg(**LEG), nowhere])

    # Not known: the way back, and N08 to itself.
    assert travel.missing(["N08", "N06"]) == [("N06", "N08"), ("N08", "N08")]
    assert travel.missing([]) == []


# --- a window -------------------------------------------------------------------------------


@pytest.mark.parametrize(("start", "end"), [(10.0, 10.0), (10.0, 9.0), (-1.0, 5.0), (NAN, 5.0)])
def test_a_window_starts_at_0_or_later_and_ends_after_it_starts(
    refuses: Refuses, start: float, end: float
) -> None:
    refuses(lambda: Window(Minutes(start), Minutes(end)), "window")


def test_a_window_covers_its_first_minute_and_not_its_last() -> None:
    hours = Window(Minutes(0.0), Minutes(480.0))

    assert hours.contains(Minutes(0.0))
    assert hours.contains(Minutes(479.999))
    assert not hours.contains(Minutes(480.0))
    assert hours.length_min == 480.0


def test_two_windows_that_only_touch_do_not_overlap() -> None:
    first, second = Window(Minutes(10.0), Minutes(20.0)), Window(Minutes(20.0), Minutes(30.0))

    assert not first.overlaps(second)
    assert not second.overlaps(first)
    assert Window(Minutes(10.0), Minutes(20.0)).overlaps(Window(Minutes(19.0), Minutes(21.0)))
    assert Window(Minutes(10.0), Minutes(20.0)).overlaps(Window(Minutes(5.0), Minutes(30.0)))
    assert not Window(Minutes(10.0), Minutes(20.0)).overlaps(Window(Minutes(21.0), Minutes(30.0)))


def test_a_window_covers_only_what_lies_whole_inside_it() -> None:
    hours = Window(Minutes(60.0), Minutes(120.0))

    assert hours.covers(Window(Minutes(60.0), Minutes(120.0)))
    assert hours.covers(Window(Minutes(90.0), Minutes(100.0)))
    assert not hours.covers(Window(Minutes(59.0), Minutes(100.0)))
    assert not hours.covers(Window(Minutes(90.0), Minutes(120.5)))
