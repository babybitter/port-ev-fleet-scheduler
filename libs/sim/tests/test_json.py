"""Saving a state as JSON and reading it back, field by field and with no trust.

A state is made of plain values and of dataclasses of them. What is written is
the fields and nothing else; what is read is every field, looked at before it is
used, and a value that is not of the shape the kernel wrote is said by a
``BrokenState`` that names the place.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, StrEnum

import pytest

from portev.domain import Minutes, Percent
from portev.domain.errors import InvariantBroken
from portev.sim._json import (
    a_number,
    a_table,
    an_array,
    an_integer,
    field_of,
    mapping,
    number,
    one_of,
    read,
    sequence,
    taken,
    text,
    to_json,
    whole,
)
from portev.sim.errors import BrokenState


class Kind(StrEnum):
    ONE = "one"
    TWO = "two"


class Rank(Enum):
    FIRST = 1
    SECOND = 2


@dataclass(frozen=True, slots=True)
class Inner:
    name: str
    minutes: Minutes
    """A measure: a new type of ``float``, written as a number and read back as one."""
    kind: Kind | None
    numbers: list[float]


@dataclass(frozen=True, slots=True)
class Outer:
    inner: Inner
    ranks: dict[str, Rank]
    kept: bool
    count: int


@dataclass(frozen=True, slots=True)
class Kept:
    """A dataclass that refuses to be made out of some values, as the ones of the domain do."""

    low: float
    high: float

    def __post_init__(self) -> None:
        if self.low > self.high:
            raise InvariantBroken(
                "a stretch", "low_before_high", f"{self.low} is above {self.high}"
            )


INNER = Inner("the first", Minutes(12.5), Kind.TWO, [1.0, 2.5])
OUTER = Outer(INNER, {"a": Rank.FIRST, "b": Rank.SECOND}, True, 3)
WRITTEN = {
    "inner": {"name": "the first", "minutes": 12.5, "kind": "two", "numbers": [1.0, 2.5]},
    "ranks": {"a": 1, "b": 2},
    "kept": True,
    "count": 3,
}

# --- written ----------------------------------------------------------------------------------


def test_plain_values_are_written_as_they_are() -> None:
    assert to_json(None) is None
    assert to_json("a text") == "a text"
    assert to_json(True) is True
    assert to_json(7) == 7
    assert to_json(2.5) == 2.5


def test_an_enum_is_written_as_its_value() -> None:
    assert to_json(Kind.ONE) == "one"
    assert to_json(Rank.SECOND) == 2


def test_a_list_a_tuple_and_a_mapping_are_written_as_json_writes_them() -> None:
    assert to_json([1, "two", None]) == [1, "two", None]
    assert to_json((Kind.ONE, 2)) == ["one", 2]
    assert to_json({"a": [Rank.FIRST], "b": {"c": Kind.TWO}}) == {"a": [1], "b": {"c": "two"}}


def test_a_dataclass_is_written_under_the_names_of_its_fields() -> None:
    assert to_json(INNER) == WRITTEN["inner"]
    assert to_json(OUTER) == WRITTEN


def test_nothing_else_can_be_saved() -> None:
    with pytest.raises(TypeError, match=r"cannot be saved"):
        to_json({1, 2})
    with pytest.raises(TypeError, match=r"cannot be saved"):
        to_json(object())
    with pytest.raises(TypeError, match=r"cannot be saved"):
        to_json(Inner)


# --- read back --------------------------------------------------------------------------------


def test_what_was_written_is_read_back_equal() -> None:
    assert read(WRITTEN["inner"], Inner, "an inner") == INNER
    assert read(WRITTEN, Outer, "an outer") == OUTER
    assert read("one", Kind, "a kind") is Kind.ONE
    assert read(2, Rank, "a rank") is Rank.SECOND


def test_a_measure_is_read_as_a_finite_number() -> None:
    assert read(12, Minutes, "a minute") == 12.0
    assert isinstance(read(12, Minutes, "a minute"), float)
    assert read(50, Percent, "a level") == 50.0


def test_a_float_is_read_from_an_integer_and_never_the_other_way() -> None:
    assert read(3, float, "a measure") == 3.0
    with pytest.raises(BrokenState, match=r"the count of an outer is 3.0 .* integer"):
        read(3.0, int, "the count of an outer")
    with pytest.raises(BrokenState, match=r"the count of an outer is True .* integer"):
        read(True, int, "the count of an outer")


def test_a_boolean_is_not_read_as_a_number_or_a_number_as_a_boolean() -> None:
    with pytest.raises(BrokenState, match=r"a measure is True .* finite number"):
        read(True, float, "a measure")
    with pytest.raises(BrokenState, match=r"the kept of an outer is 1 .* true or false"):
        read(1, bool, "the kept of an outer")


def test_nothing_is_read_for_a_field_that_may_be_nothing_and_something_otherwise() -> None:
    assert read(None, Kind | None, "a kind") is None
    assert read("one", Kind | None, "a kind") is Kind.ONE
    assert read(None, list[float] | None, "numbers") is None
    with pytest.raises(BrokenState, match=r"a kind is 3 in the saved state; it is one of"):
        read(3, Kind | None, "a kind")


def test_a_field_that_is_not_there_is_said_not_to_be_there() -> None:
    with pytest.raises(BrokenState, match=r"an inner has no name in the saved state"):
        read({"minutes": 1.0}, Inner, "an inner")
    with pytest.raises(BrokenState, match=r"^the world has no now in the saved state$"):
        field_of({}, "now", "the world")


def test_a_value_of_the_wrong_shape_is_said_where_it_is() -> None:
    broken = WRITTEN | {"kept": "yes"}
    with pytest.raises(BrokenState, match=r"the kept of an outer is 'yes' .* true or false"):
        read(broken, Outer, "an outer")

    broken = WRITTEN | {"inner": [1, 2]}
    with pytest.raises(BrokenState) as said:
        read(broken, Outer, "an outer")
    assert (
        str(said.value)
        == "the inner of an outer is [1, 2] in the saved state; it has to be an object"
    )

    broken = WRITTEN | {"ranks": [1]}
    with pytest.raises(BrokenState) as said:
        read(broken, Outer, "an outer")
    assert (
        str(said.value) == "the ranks of an outer is [1] in the saved state; it has to be an object"
    )


def test_an_item_of_a_list_or_a_mapping_is_named_by_its_place() -> None:
    inner = WRITTEN["inner"] | {"numbers": [1.0, "two"]}
    with pytest.raises(BrokenState, match=r"item 2 of the numbers of an inner is 'two'"):
        read(inner, Inner, "an inner")

    outer = WRITTEN | {"ranks": {"a": 1, "b": "second"}}
    with pytest.raises(
        BrokenState, match=r"the value under 'b' of the ranks of an outer is 'second'"
    ):
        read(outer, Outer, "an outer")

    outer = WRITTEN | {"ranks": {3: 1}}
    with pytest.raises(BrokenState, match=r"a key of the ranks of an outer is 3 .* a text"):
        read(outer, Outer, "an outer")


def test_an_unknown_member_of_an_enum_lists_the_ones_there_are() -> None:
    with pytest.raises(BrokenState) as said:
        read("three", Kind, "the kind of an inner")
    assert str(said.value) == (
        "the kind of an inner is 'three' in the saved state; it is one of 'one', 'two'"
    )
    with pytest.raises(BrokenState, match=r"a rank is 3 in the saved state; it is one of 1, 2"):
        read(3, Rank, "a rank")


def test_what_is_not_json_at_all_is_refused_before_anything_is_made_of_it() -> None:
    with pytest.raises(BrokenState, match=r"an inner is 5 .* an object"):
        read(5, Inner, "an inner")
    with pytest.raises(BrokenState, match=r"the numbers of an inner is 5 .* an array"):
        read(WRITTEN["inner"] | {"numbers": 5}, Inner, "an inner")


def test_a_dataclass_that_cannot_be_made_of_what_was_saved_is_a_broken_state() -> None:
    with pytest.raises(BrokenState) as said:
        read({"low": 4.0, "high": 2.0}, Kept, "a stretch")
    assert (
        str(said.value)
        == "a stretch is not as it was saved: a stretch breaks low_before_high: 4.0 is above 2.0"
    )


def test_a_shape_the_kernel_never_wrote_cannot_be_read_back() -> None:
    with pytest.raises(TypeError, match=r"cannot be read back"):
        read([1], set[int], "a set of numbers")
    with pytest.raises(TypeError, match=r"cannot be read back"):
        read([1], tuple[int, ...], "a tuple of numbers")
    with pytest.raises(TypeError, match=r"cannot be read back"):
        read(1, "an int, as a text", "an annotation that is not a type")
    # A class that is neither a member of an enum nor a record of fields.
    with pytest.raises(TypeError, match=r"cannot be read back"):
        read({}, dict, "a bare class")
    with pytest.raises(TypeError, match=r"cannot be read back"):
        read(1, object, "the class of everything")


# --- the small readers ------------------------------------------------------------------------


def test_the_readers_that_look_at_one_value() -> None:
    assert (a_table({}), an_array([]), an_integer(3), a_number(2.5)) == (True, True, True, True)
    assert (a_table([]), an_array({}), an_integer(True), a_number(True)) == (
        False,
        False,
        False,
        False,
    )
    assert (a_number(float("inf")), a_number(float("nan"))) == (False, False)


def test_whole_number_and_text_say_what_is_wrong_and_where() -> None:
    assert (whole(3, "a count"), number(2, "a measure"), text("a", "a name")) == (3, 2.0, "a")
    with pytest.raises(
        BrokenState, match=r"a count is '3' in the saved state; it has to be an integer"
    ):
        whole("3", "a count")
    with pytest.raises(BrokenState, match=r"a measure is inf .* finite number"):
        number(float("inf"), "a measure")
    with pytest.raises(BrokenState, match=r"a name is '' in the saved state; it has to be a text"):
        text("", "a name")


def test_mapping_and_sequence_say_what_they_were_given() -> None:
    assert mapping({"a": 1}, "a table") == {"a": 1}
    assert sequence([1, 2], "a row") == [1, 2]
    with pytest.raises(
        BrokenState, match=r"a table is None in the saved state; it has to be an object"
    ):
        mapping(None, "a table")
    with pytest.raises(
        BrokenState, match=r"a row is 'ab' in the saved state; it has to be an array"
    ):
        sequence("ab", "a row")
    with pytest.raises(
        BrokenState, match=r"a row is \(1, 2\) in the saved state; it has to be an array"
    ):
        sequence((1, 2), "a row")


def test_taken_hands_on_where_the_field_was() -> None:
    assert taken({"a": 3}, "a", whole, "a table") == 3
    with pytest.raises(BrokenState, match=r"the a of a table is 'x' .* integer"):
        taken({"a": "x"}, "a", whole, "a table")
    with pytest.raises(BrokenState, match=r"a table has no a in the saved state"):
        taken({}, "a", whole, "a table")


def test_one_of_finds_a_member_by_its_value_and_refuses_anything_else() -> None:
    assert one_of("two", Kind, "a kind") is Kind.TWO
    with pytest.raises(BrokenState):
        one_of(None, Kind, "a kind")
