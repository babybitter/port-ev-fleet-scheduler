"""Reading back a state that was saved as JSON, with a name for what is not as it should be.

A saved state is read with no trust: it may have been written by another
version of the kernel, or belong to another scenario. Every value is looked at
before it is used, and whatever is not of the shape the kernel wrote is said
by a ``BrokenState`` that names the place.

A state is made of plain values and of dataclasses of them. ``to_json`` writes
such a value, and ``read`` takes one back by the type it was declared with, so
that every field written is read, and none is read that was not written.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import Field, fields, is_dataclass
from enum import Enum
from functools import cache
from types import UnionType
from typing import (
    Any,
    NewType,
    TypeGuard,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)

from portev.domain import InvariantBroken
from portev.sim.errors import BrokenState

NOTHING = type(None)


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


def taken[T](
    data: Mapping[str, object], name: str, how: Callable[[object, str], T], what: str
) -> T:
    """The field `name` of `data`, as `how` reads it. `how` is told where the field was."""
    return how(field_of(data, name, what), f"the {name} of {what}")


def one_of[E: Enum](value: object, kind: type[E], what: str) -> E:
    """The member of `kind` that is named `value` in JSON."""
    for member in kind:
        if member.value == value:
            return member
    listed = ", ".join(repr(member.value) for member in kind)
    raise BrokenState(f"{what} is {value!r} in the saved state; it is one of {listed}")


def to_json(value: object) -> object:
    """`value` as JSON writes it: what a saved state is made of.

    A plain value stays as it is. A dataclass becomes an object under the names
    of its fields, a member of an enum the name it has in JSON, and a list, a
    tuple or a mapping what JSON writes for those. Nothing else is saved.
    """
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Mapping):
        table = cast(Mapping[object, object], value)
        return {str(key): to_json(item) for key, item in table.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in cast(Sequence[object], value)]
    if is_dataclass(value) and not isinstance(value, type):
        return {one.name: to_json(getattr(value, one.name)) for one in fields(value)}
    raise TypeError(f"{value!r} cannot be saved: it is none of the shapes a state is made of")


def read(value: object, as_type: object, what: str) -> Any:
    """What a field declared `as_type` makes of `value`.

    `as_type` is an annotation: ``str``, ``int``, ``float``, ``bool``, a measure
    (a ``NewType`` of ``float``), an enum, a dataclass of such fields, a list
    or a mapping of them, or any of these or nothing (``X | None``). Each value
    is looked at before it is used, and one that is not of that shape is said
    by a ``BrokenState`` that names the place.
    """
    if get_origin(as_type) in (Union, UnionType):
        parts = [part for part in get_args(as_type) if part is not NOTHING]
        if value is None and len(parts) < len(get_args(as_type)):
            return None
        return read(value, parts[0], what)
    if as_type is str:
        if isinstance(value, str):
            return value
        raise BrokenState(f"{what} is {value!r} in the saved state; it has to be a text")
    if as_type is bool:
        if isinstance(value, bool):
            return value
        raise BrokenState(f"{what} is {value!r} in the saved state; it is true or false")
    if as_type is int:
        return whole(value, what)
    if as_type is float:
        return number(value, what)
    if isinstance(as_type, NewType):
        return cast(Callable[[float], Any], as_type)(number(value, what))
    if isinstance(as_type, type):
        kind = cast(type[Any], as_type)
        if issubclass(kind, Enum):
            return one_of(value, kind, what)
        if is_dataclass(kind):
            return _record(kind, value, what)
    if get_origin(as_type) is list:
        item = get_args(as_type)[0]
        return [
            read(one, item, f"item {count} of {what}")
            for count, one in enumerate(sequence(value, what), 1)
        ]
    if get_origin(as_type) is dict:
        key, item = get_args(as_type)
        return {
            read(name, key, f"a key of {what}"): read(
                one, item, f"the value under {name!r} of {what}"
            )
            for name, one in mapping(value, what).items()
        }
    raise TypeError(f"{as_type!r} cannot be read back: it is none of the shapes a state is made of")


def _record(of: type[Any], value: object, what: str) -> Any:
    """A dataclass read back from an object, every field of it looked at."""
    saved = mapping(value, what)
    declared = _declared(of)

    def read_in(one: Field[Any]) -> Any:
        return read(
            field_of(saved, one.name, what), declared[one.name], f"the {one.name} of {what}"
        )

    try:
        return of(**{one.name: read_in(one) for one in fields(of)})
    except InvariantBroken as error:
        raise BrokenState(f"{what} is not as it was saved: {error}") from error


@cache
def _declared(of: type[Any]) -> dict[str, Any]:
    """What each field of a record of kind `of` is declared as.

    Found out once for a kind of record: it does not change while the kernel
    runs, and finding it out is most of the work of reading a record back.
    """
    return get_type_hints(of)
