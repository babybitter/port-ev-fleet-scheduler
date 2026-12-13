"""A stretch of the shift over which something holds or may happen."""

from __future__ import annotations

from dataclasses import dataclass

from portev.domain.errors import InvariantBroken
from portev.domain.units import Minutes


@dataclass(frozen=True, slots=True)
class Window:
    """Every minute from `start_min` up to, not counting, `end_min`.

    A window is for what occupies time or is available over time: the hours of
    a charger, a charging session, a tariff period. A task is not a window. It
    may start at or after its release and has to be finished by its deadline,
    the deadline itself included.
    """

    start_min: Minutes
    end_min: Minutes

    def __post_init__(self) -> None:
        if not (self.start_min >= 0.0 and self.end_min > self.start_min):
            raise InvariantBroken(
                "window",
                "window",
                f"it runs from {self.start_min} to {self.end_min};"
                " a window starts at 0 or later and ends after it starts",
            )

    @property
    def length_min(self) -> Minutes:
        return Minutes(self.end_min - self.start_min)

    def contains(self, at_min: Minutes) -> bool:
        return self.start_min <= at_min < self.end_min

    def overlaps(self, other: Window) -> bool:
        """True when the two share a minute. Two that only touch do not."""
        return self.start_min < other.end_min and other.start_min < self.end_min

    def covers(self, other: Window) -> bool:
        """True when `other` lies whole inside this one."""
        return self.start_min <= other.start_min and other.end_min <= self.end_min
