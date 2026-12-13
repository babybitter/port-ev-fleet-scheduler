"""Events, and the queue of those still to come.

An event is what the run says happened. It is given its number when it is
emitted, and the numbers rise by one, so that whoever reads them can drop a
duplicate and ask for what came after a gap. Until then it waits in the queue
with the minute at which it will happen.

The kernel knows no event type. The names and the payloads are those of the
event catalog (``contracts/events/catalog.v1.json``), and it is the world that
makes them: the kernel keeps them in order and numbers them.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from portev.domain import Minutes
from portev.sim._json import field_of, mapping, number, sequence, text, whole
from portev.sim.errors import BrokenState

TIME_DIGITS = 9
"""Digits of a minute at which events are told apart.

Two events that are the same moment by the arithmetic of the shift can come
out a few units of the last place apart: ``100.948 - 8.567 + 8.567`` is not
``100.948``. Rounded to nine digits they are the moment they are, and which of
them the run emits first is then decided by the order they were given, and not
by a rounding error of the arithmetic that found their minute. Nine digits is
a thousandth of a microsecond: far below anything a shift can tell apart, and
far above the error.
"""


def on_the_clock(t_min: Minutes) -> float:
    """The minute as the queue tells events apart."""
    return round(t_min, TIME_DIGITS)


@dataclass(frozen=True, slots=True)
class EventDraft:
    """An event that has not happened yet: all of it but its number.

    `payload` holds plain values (numbers, texts, booleans, none, lists and
    objects), as JSON does: a saved state holds the events still to come, and
    the API keeps it as JSON.
    """

    t: Minutes
    type: str
    entity: str
    payload: Mapping[str, object]

    def __post_init__(self) -> None:
        if not self.type:
            raise ValueError("An event has to have a type")
        if not self.entity:
            raise ValueError(f"The {self.type} event has to have an entity")
        object.__setattr__(self, "payload", dict(self.payload))

    def to_json(self) -> dict[str, object]:
        return {
            "t": self.t,
            "type": self.type,
            "entity": self.entity,
            "payload": dict(self.payload),
        }

    def happened(self, seq: int) -> Event:
        """The same event with the number it is emitted under."""
        return Event(seq, self.t, self.type, self.entity, dict(self.payload))


@dataclass(frozen=True, slots=True)
class Event:
    """An event as the run emitted it."""

    seq: int
    t: Minutes
    type: str
    entity: str
    payload: Mapping[str, object]

    def to_json(self) -> dict[str, object]:
        """The event as the event contract writes it."""
        return {
            "seq": self.seq,
            "t": self.t,
            "type": self.type,
            "entity": self.entity,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True, order=True)
class Entry:
    """One event waiting in the queue.

    Entries come out by their minute, then by the order they were given, then
    by the order they came in. The serial number is unique, so nothing after
    it is ever looked at to tell two entries apart.
    """

    t: float
    order: int
    serial: int
    draft: EventDraft = field(compare=False)
    tag: str | None = field(default=None, compare=False)


class EventQueue:
    """The events still to come, in the order they will."""

    __slots__ = ("_cancelled", "_heap", "_serial")

    def __init__(self) -> None:
        self._heap: list[Entry] = []
        self._serial = 0
        self._cancelled: set[str] = set()

    def push(self, draft: EventDraft, order: int = 0, *, tag: str | None = None) -> None:
        """Put an event at the minute it names.

        `order` tells events of one minute apart; the lower comes first. `tag`
        names what the event belongs to, so that all the events of one thing
        can be dropped together before they happen.
        """
        self._serial += 1
        entry = Entry(on_the_clock(draft.t), order, self._serial, draft, tag)
        heapq.heappush(self._heap, entry)

    def cancel(self, tag: str) -> None:
        """Drop every event tagged `tag` that has not happened yet.

        They are not taken out of the queue here: the queue is a heap, and
        taking one entry out of the middle of it costs more than skipping the
        entry when its minute comes.
        """
        self._cancelled.add(tag)

    def peek(self) -> Entry | None:
        """The event that happens next, or none when nothing is left."""
        while self._heap and self._heap[0].tag in self._cancelled:
            heapq.heappop(self._heap)
        return self._heap[0] if self._heap else None

    def pop(self) -> Entry | None:
        """Take the event that happens next, or none when nothing is left."""
        entry = self.peek()
        if entry is not None:
            heapq.heappop(self._heap)
        return entry

    def __len__(self) -> int:
        """How many events are still to come, dropped ones not counted."""
        return sum(1 for entry in self._heap if entry.tag not in self._cancelled)

    def __iter__(self) -> Iterator[Entry]:
        """The entries as they lie in the queue, which is not the order they come out in."""
        return iter(list(self._heap))

    def to_json(self) -> dict[str, object]:
        return {
            "serial": self._serial,
            "cancelled": sorted(self._cancelled),
            "entries": [
                {
                    "order": entry.order,
                    "serial": entry.serial,
                    "tag": entry.tag,
                    "event": entry.draft.to_json(),
                }
                for entry in self._heap
            ],
        }

    @classmethod
    def from_json(cls, data: object) -> EventQueue:
        queue = cls()
        saved = mapping(data, "the queue of events still to come")
        queue._serial = whole(field_of(saved, "serial", "the queue"), "the serial of the queue")
        dropped = sequence(field_of(saved, "cancelled", "the queue"), "the dropped tags")
        for name in dropped:
            queue._cancelled.add(text(name, "a dropped tag"))
        entries = sequence(field_of(saved, "entries", "the queue"), "the events still to come")
        for item in entries:
            queue._heap.append(_entry_of(mapping(item, "an event still to come")))
        heapq.heapify(queue._heap)
        return queue


def _entry_of(entry: Mapping[str, object]) -> Entry:
    """One event of a saved queue, with every part of it looked at."""

    def kept(name: str) -> object:
        return field_of(entry, name, "an event still to come")

    tag = kept("tag")
    if tag is not None and not isinstance(tag, str):
        raise BrokenState(
            f"the tag of an event still to come is {tag!r} in the saved state;"
            " it is a text or nothing"
        )
    draft = _draft_of(mapping(kept("event"), "the event of an event still to come"))
    return Entry(
        on_the_clock(draft.t),
        whole(kept("order"), "the order of an event still to come"),
        whole(kept("serial"), "the serial number of an event still to come"),
        draft,
        tag,
    )


def _draft_of(event: Mapping[str, object]) -> EventDraft:
    """The event of a saved queue; its minute is rounded the way the queue rounds it."""

    def kept(name: str) -> object:
        return field_of(event, name, "an event still to come")

    return EventDraft(
        Minutes(number(kept("t"), "the minute of an event still to come")),
        text(kept("type"), "the type of an event still to come"),
        text(kept("entity"), "the entity of an event still to come"),
        mapping(kept("payload"), "the payload of an event still to come"),
    )
