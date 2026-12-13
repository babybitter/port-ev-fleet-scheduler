"""Reading back a state that was saved as JSON, with a name for what is not as it should be.

A saved state is read with no trust: it may have been written by another
version of the kernel, or belong to another scenario. Every value is looked at
before it is used, and whatever is not of the shape the kernel wrote is said
by a ``BrokenState`` that names the place.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TypeGuard

from portev.sim.errors import BrokenState


def a_table(value: object) -> TypeGuard[dict[str, object]]:
    """An object of JSON, where the kernel wrote one: a table with named fields."""
    return isinstance(value, dict)


def an_array(value: object) -> TypeGuard[list[object]]:
    """An array of JSON."""
    return isinstance(value, list)


def an_integer(value: object) -> TypeGuard[int]:
    """An integer, and not a boolean: JSON writes a boolean as one of its two words."""
    return isinstance(value, int) and not isinstance(value, bool)


def a_number(value: object) -> TypeGuard[int | float]:
    """A number that is one: not a boolean, not infinite, not missing."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def mapping(value: object, what: str) -> Mapping[str, object]:
    if not a_table(value):
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be an object")
    return value


def sequence(value: object, what: str) -> Sequence[object]:
    if not an_array(value):
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be an array")
    return value


def whole(value: object, what: str) -> int:
    """An integer, written without a point.

    A number with a point is refused even when it is whole: a count that was
    saved as ``3.0`` did not come from this kernel, and a seed saved as a
    floating point number may have lost digits on the way.
    """
    if not an_integer(value):
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be an integer")
    return value


def number(value: object, what: str) -> float:
    """A measure: a finite number.

    JSON has no way to write infinity or a value that is not a number, so one
    in a saved state did not come through JSON.
    """
    if not a_number(value):
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be a finite number")
    return float(value)


def text(value: object, what: str) -> str:
    """A string that says something."""
    if not isinstance(value, str) or not value:
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be a text")
    return value


def field_of(data: Mapping[str, object], name: str, what: str) -> object:
    """The value under `name`, when there is one."""
    try:
        return data[name]
    except KeyError:
        raise BrokenState(f"{what} has no {name} in the saved state") from None
