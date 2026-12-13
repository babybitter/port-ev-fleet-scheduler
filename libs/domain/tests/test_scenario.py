"""A scenario as a whole: what no entity can see on its own."""

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from portev.domain import (
    InvariantBroken,
    Kilometres,
    LoadRegime,
    Minutes,
    Scenario,
    Task,
    TravelLeg,
    Window,
)

type Refuses = Callable[[Callable[[], object], str], None]


def parts(scenario: Scenario) -> dict[str, Any]:
    """What a scenario is made of, as its constructor is given it."""
    return {
        "scenario_id": scenario.scenario_id,
        "seed": scenario.seed,
        "load_regime": scenario.load_regime,
        "shift_length_min": scenario.shift_length_min,
        "generation_version": scenario.generation_version,
        "nodes": list(scenario.nodes.values()),
        "edges": list(scenario.edges.values()),
        "legs": list(scenario.travel),
        "tasks": list(scenario.tasks.values()),
        "vehicles": list(scenario.vehicles.values()),
        "stations": list(scenario.stations.values()),
        "chargers": list(scenario.chargers.values()),
    }


def rebuilt(scenario: Scenario, **changes: Any) -> Scenario:
    """The scenario made again, with what `changes` names changed."""
    return Scenario(**{**parts(scenario), **changes})


# --- what the data set holds ----------------------------------------------------------------


def test_every_scenario_of_the_data_set_is_made_whole(
    scenario_ids: list[str], scenario_of: Callable[[str], Scenario]
) -> None:
    for scenario_id in scenario_ids:
        scenario = scenario_of(scenario_id)

        assert scenario.scenario_id == scenario_id
        assert (len(scenario.nodes), len(scenario.edges), len(scenario.travel)) == (12, 17, 144)
        assert (len(scenario.tasks), len(scenario.vehicles)) == (40, 10)
        assert (len(scenario.chargers), len(scenario.stations)) == (3, 3)
        assert scenario.shift == Window(Minutes(0.0), Minutes(480.0))
        assert scenario.generation_version == "1.0.0"


def test_the_scenarios_come_in_three_regimes_of_ten(
    scenario_ids: list[str], scenario_of: Callable[[str], Scenario]
) -> None:
    regimes = Counter(scenario_of(scenario_id).load_regime for scenario_id in scenario_ids)

    assert regimes == {LoadRegime.NORMAL: 10, LoadRegime.PEAK: 10, LoadRegime.STRESS: 10}


def test_the_way_from_any_node_to_any_other_is_known(s003: Scenario) -> None:
    assert s003.travel.missing(list(s003.nodes)) == []


def test_the_chargers_stand_at_three_nodes_and_each_node_has_its_station(s003: Scenario) -> None:
    assert sorted(charger.node_id for charger in s003.chargers.values()) == ["N00", "N06", "N11"]
    assert sorted(station.station_id for station in s003.stations.values()) == [
        "S003-ST01",
        "S003-ST02",
        "S003-ST03",
    ]
    for charger in s003.chargers.values():
        assert s003.stations[charger.station_id].node_id == charger.node_id
        assert s003.stations[charger.station_id].max_power_kw == charger.power_kw


def test_what_a_scenario_holds_cannot_be_changed_behind_its_back(
    s003: Scenario, t018: Task
) -> None:
    with pytest.raises(TypeError):
        s003.tasks["S003-T999"] = t018  # type: ignore[index]

    with pytest.raises(AttributeError):
        s003.seed = 1  # type: ignore[misc]


# --- identifiers and references -------------------------------------------------------------


@pytest.mark.parametrize(
    "collection",
    ["nodes", "edges", "legs", "tasks", "vehicles", "stations", "chargers"],
)
def test_two_of_a_kind_do_not_share_an_identifier(
    refuses: Refuses, s003: Scenario, collection: str
) -> None:
    of_a_kind = parts(s003)[collection]

    refuses(lambda: rebuilt(s003, **{collection: [*of_a_kind, of_a_kind[0]]}), "primary-key")


@pytest.mark.parametrize(
    ("collection", "field", "value"),
    [
        ("edges", "to_node", "N99"),
        ("tasks", "origin_node", "N99"),
        ("tasks", "destination_node", "N99"),
        ("vehicles", "initial_node", "N99"),
        ("stations", "node_id", "N99"),
        ("chargers", "node_id", "N99"),
        ("chargers", "station_id", "S003-ST99"),
    ],
)
def test_an_entity_that_names_something_the_scenario_does_not_have_is_refused(
    refuses: Refuses, s003: Scenario, collection: str, field: str, value: str
) -> None:
    one = next(iter(parts(s003)[collection]))

    refuses(lambda: rebuilt(s003, **{collection: [replace(one, **{field: value})]}), "reference")


def test_what_a_broken_reference_says_names_the_offender(s003: Scenario, t018: Task) -> None:
    with pytest.raises(
        InvariantBroken, match="scenario S003 breaks reference: task S003-T018 is at N99"
    ) as caught:
        rebuilt(s003, tasks=[replace(t018, origin_node="N99")])

    assert (caught.value.entity, caught.value.rule) == ("scenario S003", "reference")


def test_a_way_between_two_nodes_that_is_not_known_is_refused(
    refuses: Refuses, s003: Scenario
) -> None:
    without_one = [leg for leg in s003.travel if (leg.from_node, leg.to_node) != ("N00", "N01")]
    assert len(without_one) == 143

    refuses(lambda: rebuilt(s003, legs=without_one), "travel-complete")
    with pytest.raises(InvariantBroken, match="no way from N00 to N01"):
        rebuilt(s003, legs=without_one)


def test_a_leg_to_a_node_the_scenario_does_not_have_is_refused(
    refuses: Refuses, s003: Scenario
) -> None:
    to_nowhere = TravelLeg(
        "N99", "N00", Kilometres(1.0), Minutes(1.0), Kilometres(1.0), Minutes(1.0)
    )

    refuses(lambda: rebuilt(s003, legs=[*s003.travel, to_nowhere]), "travel-complete")
    with pytest.raises(InvariantBroken, match="leg N99-N00"):
        rebuilt(s003, legs=[*s003.travel, to_nowhere])


def test_many_offenders_are_counted_instead_of_all_being_spelled_out(s003: Scenario) -> None:
    # 12 nodes, so 144 ways are missing: five are named, the rest are counted.
    with pytest.raises(InvariantBroken, match="; and 139 more"):
        rebuilt(s003, legs=[])


# --- the scenario itself --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "rule"),
    [
        ("scenario_id", " ", "id_not_blank"),
        ("generation_version", "", "generation_version_not_blank"),
        ("seed", -1, "seed_non_negative"),
        ("shift_length_min", 0.0, "shift_length_positive"),
        ("shift_length_min", -480.0, "shift_length_positive"),
    ],
)
def test_a_scenario_that_breaks_a_rule_of_its_own_is_refused_by_name(
    refuses: Refuses, s003: Scenario, field: str, value: Any, rule: str
) -> None:
    refuses(lambda: rebuilt(s003, **{field: value}), rule)


def test_a_scenario_may_hold_nothing_and_still_be_one(s003: Scenario) -> None:
    nothing = rebuilt(
        s003, nodes=[], edges=[], legs=[], tasks=[], vehicles=[], stations=[], chargers=[]
    )

    assert len(nothing.travel) == 0
    assert nothing.shift == Window(Minutes(0.0), Minutes(480.0))
