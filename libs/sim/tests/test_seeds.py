"""The randomness of a run: streams apart by name, from one root, the same every time,
and going on where they were after being saved."""

from __future__ import annotations

import json
import random

import pytest

from portev.sim import LARGEST_SEED, Seeds, derived
from portev.sim.errors import BrokenState
from tests.support.broken import MISSING, Path, break_at

ROOT = 20261212


def drawn(stream: random.Random, how_many: int = 4) -> list[float]:
    return [stream.random() for _ in range(how_many)]


# --- one root, streams apart by name ---------------------------------------------------------


def test_the_same_seed_gives_the_same_numbers() -> None:
    assert drawn(Seeds(ROOT).stream("lot")) == drawn(Seeds(ROOT).stream("lot"))
    assert drawn(Seeds(ROOT).stream("lot")) != drawn(Seeds(ROOT + 1).stream("lot"))


def test_two_streams_are_apart_by_name() -> None:
    seeds = Seeds(ROOT)

    assert drawn(seeds.stream("lot")) != drawn(seeds.stream("solver"))


def test_a_stream_is_the_generator_made_from_the_root_and_its_name() -> None:
    assert drawn(Seeds(ROOT).stream("lot")) == drawn(random.Random(derived(ROOT, "lot")))


def test_what_a_stream_has_drawn_is_not_felt_by_another() -> None:
    keen = Seeds(ROOT)
    for _ in range(50):
        keen.stream("lot").random()

    assert drawn(keen.stream("solver")) == drawn(Seeds(ROOT).stream("solver"))


def test_a_stream_is_the_however_many_times_it_is_asked_for() -> None:
    seeds = Seeds(ROOT)

    assert seeds.stream("lot") is seeds.stream("lot")


def test_the_seed_of_a_stream_is_the_same_on_every_machine_and_every_run() -> None:
    """The hash of a text in Python is not, so the name is hashed another way.

    The numbers are what this way gives; another way would give others, and a
    run made before would not be made again.
    """
    assert derived(ROOT, "lot") == 13665496927849701076
    assert derived(ROOT, "solver") == 433085430647497266
    assert derived(0, "lot") == 1319695536180128328
    assert derived(ROOT, "lot") != derived(ROOT, "to_l")


def test_a_seed_is_64_bits_and_no_wider() -> None:
    assert LARGEST_SEED == 2**64 - 1
    assert drawn(Seeds(LARGEST_SEED).stream("lot")) == drawn(Seeds(LARGEST_SEED).stream("lot"))

    with pytest.raises(ValueError, match="64 bits"):
        Seeds(-1)
    with pytest.raises(ValueError, match="64 bits"):
        Seeds(LARGEST_SEED + 1)
    with pytest.raises(ValueError, match="64 bits"):
        derived(-1, "lot")


def test_a_stream_has_to_have_a_name() -> None:
    with pytest.raises(ValueError, match="name"):
        Seeds(ROOT).stream("")


# --- saved, and read back --------------------------------------------------------------------


def used() -> Seeds:
    seeds = Seeds(ROOT)
    drawn(seeds.stream("lot"), 6)
    drawn(seeds.stream("solver"), 2)
    return seeds


def test_a_stream_goes_on_where_it_was_after_being_saved() -> None:
    straight_on = Seeds(ROOT)
    drawn(straight_on.stream("lot"), 6)
    drawn(straight_on.stream("solver"), 2)
    expected_lot = drawn(straight_on.stream("lot"))
    expected_solver = drawn(straight_on.stream("solver"))

    read_back = Seeds.from_json(json.loads(json.dumps(used().to_json())))

    assert read_back.root == ROOT
    assert drawn(read_back.stream("lot")) == expected_lot
    assert drawn(read_back.stream("solver")) == expected_solver


def test_only_the_streams_that_were_asked_for_are_saved() -> None:
    assert Seeds(ROOT).to_json() == {"root": ROOT, "streams": []}

    streams = used().to_json()["streams"]
    assert isinstance(streams, list)
    assert [stream["name"] for stream in streams] == ["lot", "solver"]


def test_a_state_can_be_saved_only_as_json() -> None:
    written = used().to_json()

    assert json.loads(json.dumps(written)) == written


def test_seeds_are_not_read_from_something_that_is_not_an_object() -> None:
    with pytest.raises(BrokenState, match="the seeds is 7 in the saved state"):
        Seeds.from_json(7)


WHERE = ("streams", 0)
BREAKS: dict[str, tuple[Path, object, str]] = {
    "there is no root": (("root",), MISSING, "the seeds has no root in the saved state"),
    "the root is not an integer": (("root",), 20261212.5, "the root seed is 20261212.5"),
    "the root is a text": (("root",), "20261212", "the root seed is '20261212'"),
    "the root is outside 64 bits": (
        ("root",),
        -1,
        "the root seed is -1 in the saved state; a seed is 64 bits",
    ),
    "there are no streams": (("streams",), MISSING, "the seeds has no streams"),
    "the streams are not an array": (("streams",), {}, "the streams of randomness is {}"),
    "a stream is not an object": (("streams",), [1], "a stream of randomness is 1"),
    "a stream has no name": ((*WHERE, "name"), MISSING, "a stream has no name"),
    "a name is not a text": ((*WHERE, "name"), 3, "the name of a stream of randomness is 3"),
    "a name is empty": ((*WHERE, "name"), "", "the name of a stream of randomness is ''"),
    "a stream has no version": (
        (*WHERE, "version"),
        MISSING,
        "a stream has no version",
    ),
    "a version is not an integer": (
        (*WHERE, "version"),
        "3",
        "the version of a stream's state is '3'",
    ),
    "a stream has no words": ((*WHERE, "words"), MISSING, "a stream has no words"),
    "the words are not an array": ((*WHERE, "words"), 1, "the words of a stream's state is 1"),
    "a word is not an integer": (
        (*WHERE, "words", 0),
        "1",
        "a word of a stream's state is '1'",
    ),
    "a word is missing": ((*WHERE, "words", 0), None, "a word of a stream's state is None"),
    "a stream has no gauss": ((*WHERE, "gauss"), MISSING, "a stream has no gauss"),
    "the words are too few": (
        (*WHERE, "words"),
        [1, 2, 3],
        "the state of a stream of randomness in the saved state cannot be set",
    ),
    "the version is not one the generator knows": (
        (*WHERE, "version"),
        99,
        "the state of a stream of randomness in the saved state cannot be set",
    ),
}


def saved_seeds() -> dict[str, object]:
    return json.loads(json.dumps(used().to_json()))


@pytest.mark.parametrize("what", sorted(BREAKS))
def test_saved_seeds_that_are_not_what_was_saved_are_said_by_name(what: str) -> None:
    saved = saved_seeds()
    path, value, said = BREAKS[what]
    break_at(saved, path, value)

    with pytest.raises(BrokenState) as caught:
        Seeds.from_json(saved)

    assert said in str(caught.value)
