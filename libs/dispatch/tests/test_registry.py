"""The policies by name: registered where they are defined, made afresh for a run."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from portev.dispatch import POLICIES, FcfsBaseline, Registry, UnknownPolicy, make, names
from portev.sim import Action, Observation


class SaysNothing:
    """A policy that asks for nothing: enough to be registered."""

    def __init__(self, name: str = "says_nothing", version: str = "0.0.1") -> None:
        self.name = name
        self.version = version

    def decide(self, obs: Observation, ctx: object) -> Sequence[Action]:
        return ()


def test_a_policy_made_by_name_is_a_new_one_every_time() -> None:
    registry = Registry()
    registry.register("says_nothing")(SaysNothing)

    first = registry.make("says_nothing")
    second = registry.make("says_nothing")

    assert isinstance(first, SaysNothing)
    assert (first.name, first.version) == ("says_nothing", "0.0.1")
    # A policy keeps what it answers between two decision points: runs never share one.
    assert first is not second
    assert registry.names() == ("says_nothing",)


def test_names_are_in_order_whatever_order_they_came_in() -> None:
    registry = Registry()
    for name in ("rolling_heuristic", "cpsat_rolling", "fcfs_baseline"):
        registry.register(name)(lambda name=name: SaysNothing(name))

    assert registry.names() == ("cpsat_rolling", "fcfs_baseline", "rolling_heuristic")


def test_a_name_is_had_by_one_policy() -> None:
    registry = Registry()
    registry.register("fcfs_baseline")(FcfsBaseline)

    with pytest.raises(ValueError) as taken:
        registry.register("fcfs_baseline")(SaysNothing)

    assert str(taken.value) == "a policy is registered as 'fcfs_baseline' already"
    # The first one is kept.
    assert isinstance(registry.make("fcfs_baseline"), FcfsBaseline)


def test_a_policy_is_registered_under_a_name() -> None:
    registry = Registry()

    with pytest.raises(ValueError) as nameless:
        registry.register("")(SaysNothing)

    assert str(nameless.value) == "a policy is registered under a name, and not under nothing"


def test_a_name_no_policy_is_registered_under_is_said_so_with_the_ones_that_are() -> None:
    registry = Registry()
    registry.register("fcfs_baseline")(FcfsBaseline)
    registry.register("rolling_heuristic")(SaysNothing)

    with pytest.raises(UnknownPolicy) as unknown:
        registry.make("rl_policy")

    assert str(unknown.value) == (
        "no policy is registered as 'rl_policy'; those that are: fcfs_baseline, rolling_heuristic"
    )
    assert (unknown.value.name, unknown.value.known) == (
        "rl_policy",
        ("fcfs_baseline", "rolling_heuristic"),
    )
    # It is a lookup that failed, as a missing key is.
    assert isinstance(unknown.value, KeyError)


def test_a_policy_that_answers_to_another_name_than_it_was_registered_under_is_not_made() -> None:
    registry = Registry()
    registry.register("fcfs_baseline")(SaysNothing)

    with pytest.raises(UnknownPolicy) as other:
        registry.make("fcfs_baseline")

    assert "no policy is registered as 'fcfs_baseline'" in str(other.value)


def test_the_fixed_baseline_is_registered_with_the_policies_of_the_system() -> None:
    assert "fcfs_baseline" in POLICIES.names()
    assert names() == POLICIES.names()
    assert isinstance(make("fcfs_baseline"), FcfsBaseline)
    assert isinstance(POLICIES.make("fcfs_baseline"), FcfsBaseline)
