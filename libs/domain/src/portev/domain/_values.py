"""How the values of an entity are looked at before the entity is made."""

from __future__ import annotations

import math

from portev.domain.errors import InvariantBroken


def require_text(entity: str, rule: str, field: str, value: str) -> None:
    if not value or not value.strip():
        raise InvariantBroken(entity, rule, f"{field} is blank")


def require_measure(entity: str, rule: str, field: str, value: float) -> None:
    """A quantity that cannot be negative: a distance, a time, an energy, a rate."""
    if not (math.isfinite(value) and value >= 0.0):
        raise InvariantBroken(entity, rule, f"{field} is {value}; it has to be 0 or more")


def require_positive(entity: str, rule: str, field: str, value: float) -> None:
    """A quantity that has to be more than nothing: a capacity, a power."""
    if not (math.isfinite(value) and value > 0.0):
        raise InvariantBroken(entity, rule, f"{field} is {value}; it has to be more than 0")
