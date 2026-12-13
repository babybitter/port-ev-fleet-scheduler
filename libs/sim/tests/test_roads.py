"""Finding again, along the edges of a scenario, the nodes a vehicle passes on a way.

The travel matrix says how far a way is; the browser moves a vehicle node by
node, so the nodes of the shortest way are found here for every departure told.
"""

from __future__ import annotations

from portev.domain import Edge, EdgeDirection, Kilometres, Minutes
from portev.sim.roads import Roads
from tests.support.yard import yard


def an_edge(edge_id: str, a: str, b: str, km: float, *, oneway: bool = False) -> Edge:
    return Edge(
        edge_id,
        a,
        b,
        Kilometres(km),
        Minutes(2.0 * km),
        1.0,
        EdgeDirection.ONEWAY if oneway else EdgeDirection.BIDIRECTIONAL,
    )


def test_the_way_along_a_row_of_nodes_passes_them_all_in_order() -> None:
    roads = Roads(yard(()).edges.values())

    assert roads.way("N0", "N3") == ["N0", "N1", "N2", "N3"]
    assert roads.way("N3", "N0") == ["N3", "N2", "N1", "N0"]
    assert roads.way("N1", "N2") == ["N1", "N2"]


def test_a_vehicle_is_at_the_node_it_is_at_already_and_no_other() -> None:
    assert Roads(yard(()).edges.values()).way("N1", "N1") == ["N1"]


def test_the_shortest_way_by_distance_is_taken_even_when_it_passes_more_nodes() -> None:
    roads = Roads(
        [
            an_edge("AB", "A", "B", 1.0),
            an_edge("BC", "B", "C", 1.0),
            an_edge("AC", "A", "C", 2.5),
        ]
    )

    assert roads.way("A", "C") == ["A", "B", "C"]
    assert roads.way("C", "A") == ["C", "B", "A"]


def test_a_way_reached_by_a_longer_way_first_is_followed_by_the_shorter() -> None:
    """C is put on the heap from A at 2.5 and from B at 2.

    The entry of 2.5 comes off after the one of 2, and is passed over.
    """
    roads = Roads(
        [
            an_edge("AB", "A", "B", 1.0),
            an_edge("AC", "A", "C", 2.5),
            an_edge("BC", "B", "C", 1.0),
            an_edge("CD", "C", "D", 1.0),
        ]
    )

    assert roads.way("A", "D") == ["A", "B", "C", "D"]


def test_an_equal_way_is_not_taken_over_the_one_found_first() -> None:
    """Ties are left to the order of the edges: the way found first stands."""
    roads = Roads(
        [
            an_edge("AB", "A", "B", 1.0),
            an_edge("BC", "B", "C", 1.0),
            an_edge("AC", "A", "C", 2.0),
        ]
    )

    assert roads.way("A", "C") == ["A", "C"]


def test_a_oneway_edge_can_be_taken_one_way_only() -> None:
    roads = Roads([an_edge("AB", "A", "B", 1.0, oneway=True), an_edge("BC", "B", "C", 1.0)])

    assert roads.way("A", "C") == ["A", "B", "C"]
    assert roads.way("B", "A") == ["B", "A"]


def test_where_the_edges_do_not_join_the_two_nodes_are_told_and_nothing_between() -> None:
    roads = Roads([an_edge("AB", "A", "B", 1.0), an_edge("CD", "C", "D", 1.0)])

    assert roads.way("A", "D") == ["A", "D"]
    assert roads.way("A", "X") == ["A", "X"]


def test_a_way_is_found_once_and_given_again() -> None:
    roads = Roads(yard(()).edges.values())

    assert roads.way("N0", "N2") is roads.way("N0", "N2")
    assert roads.way("N0", "N2") is not roads.way("N2", "N0")
