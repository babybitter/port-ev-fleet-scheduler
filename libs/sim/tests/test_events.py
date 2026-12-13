"""The queue of the events still to come: in what order they come out, how they are dropped,
and how they are saved and read back.

What is at stake is the order. Two events that are the same moment have to be
known to be, whichever way the arithmetic that found their minutes went, or
the run would say things in an order that depends on a rounding error.
"""

from __future__ import annotations

import json

import pytest

from portev.domain import Minutes
from portev.sim import TIME_DIGITS, Event, EventDraft, EventQueue, on_the_clock
from portev.sim.errors import BrokenState
from tests.support.broken import MISSING, Path, break_at


def a_draft(t_min: float, entity: str = "E", type: str = "x.y") -> EventDraft:
    return EventDraft(Minutes(t_min), type, entity, {"entity": entity})


def drained(queue: EventQueue) -> list[str]:
    """The entities of the events as they come out of the queue, until it is empty."""
    out = []
    while (entry := queue.pop()) is not None:
        out.append(entry.draft.entity)
    return out


def test_events_come_out_by_their_minute_whatever_order_they_came_in() -> None:
    queue = EventQueue()
    for minute in (30.0, 10.0, 20.0, 0.0):
        queue.push(a_draft(minute, str(minute)))

    assert drained(queue) == ["0.0", "10.0", "20.0", "30.0"]


def test_events_of_one_minute_come_out_by_the_order_they_were_given() -> None:
    queue = EventQueue()
    queue.push(a_draft(5.0, "last", "x.a"), order=30)
    queue.push(a_draft(5.0, "middle", "x.b"), order=20)
    queue.push(a_draft(5.0, "first", "x.c"), order=10)

    assert drained(queue) == ["first", "middle", "last"]


def test_events_of_one_minute_and_one_order_come_out_in_the_order_they_came_in() -> None:
    queue = EventQueue()
    for entity in ("third", "first", "second"):
        queue.push(a_draft(5.0, entity))

    assert drained(queue) == ["third", "first", "second"]


def test_two_minutes_that_are_the_same_by_arithmetic_are_the_same_minute() -> None:
    """``100.948 - 8.567 + 8.567`` is not ``100.948``. An event must not come out after one
    it is at the same moment as, because of that."""
    worked_out = 100.948 - 8.567 + 8.567
    assert worked_out != 100.948

    queue = EventQueue()
    queue.push(a_draft(worked_out, "given first", "x.a"))
    queue.push(a_draft(100.948, "given second", "x.a"))

    assert drained(queue) == ["given first", "given second"]
    assert on_the_clock(Minutes(worked_out)) == on_the_clock(Minutes(100.948)) == 100.948


def test_minutes_are_told_apart_below_a_millisecond_and_above_a_nanosecond() -> None:
    queue = EventQueue()
    queue.push(a_draft(100.948000001, "later", "x.a"))
    queue.push(a_draft(100.948, "earlier", "x.a"))

    assert drained(queue) == ["earlier", "later"]
    assert TIME_DIGITS == 9
    assert on_the_clock(Minutes(100.9480000004)) == on_the_clock(Minutes(100.948))


def test_the_queue_says_what_comes_next_without_taking_it() -> None:
    queue = EventQueue()
    queue.push(a_draft(1.0, "one"))
    queue.push(a_draft(2.0, "two"))

    entry = queue.peek()

    assert entry is not None and entry.draft.entity == "one"
    assert len(queue) == 2
    assert drained(queue) == ["one", "two"]
    assert queue.peek() is None
    assert queue.pop() is None
    assert len(queue) == 0


def test_what_is_dropped_does_not_come_out() -> None:
    queue = EventQueue()
    queue.push(a_draft(1.0, "kept", "x.a"), tag="keep")
    queue.push(a_draft(2.0, "dropped first", "x.a"), tag="drop")
    queue.push(a_draft(3.0, "kept too", "x.a"))
    queue.push(a_draft(4.0, "dropped last", "x.a"), tag="drop")

    queue.cancel("drop")

    assert len(queue) == 2
    assert drained(queue) == ["kept", "kept too"]


def test_dropping_a_label_nothing_carries_drops_nothing() -> None:
    queue = EventQueue()
    queue.push(a_draft(1.0, "one"))

    queue.cancel("nothing")

    assert drained(queue) == ["one"]


def test_an_event_is_dropped_only_if_it_has_not_happened() -> None:
    queue = EventQueue()
    queue.push(a_draft(1.0, "happened", "x.a"), tag="late")
    assert queue.pop() is not None

    queue.cancel("late")

    assert len(queue) == 0


def test_the_entries_as_they_lie_in_the_queue_can_be_looked_at() -> None:
    queue = EventQueue()
    queue.push(a_draft(1.0, "one"))
    queue.push(a_draft(2.0, "two"))

    assert sorted(entry.draft.entity for entry in queue) == ["one", "two"]


# --- the event itself ------------------------------------------------------------------------


def test_a_draft_has_to_have_a_type_and_an_entity() -> None:
    with pytest.raises(ValueError, match="type"):
        EventDraft(Minutes(0.0), "", "E", {})
    with pytest.raises(ValueError, match="entity"):
        EventDraft(Minutes(0.0), "x.y", "", {})


def test_a_draft_keeps_a_copy_of_its_payload() -> None:
    payload: dict[str, object] = {"a": 1}
    draft = EventDraft(Minutes(0.0), "x.y", "E", payload)
    payload["a"] = 2

    assert draft.payload == {"a": 1}


def test_a_draft_happens_under_a_number() -> None:
    draft = EventDraft(Minutes(12.5), "x.y", "E", {"a": 1})

    event = draft.happened(7)

    assert event == Event(7, Minutes(12.5), "x.y", "E", {"a": 1})
    assert (event.seq, event.t, event.type, event.entity, event.payload) == (
        7,
        12.5,
        "x.y",
        "E",
        {"a": 1},
    )


def test_an_event_is_written_as_the_contract_writes_it() -> None:
    event = Event(7, Minutes(12.5), "x.y", "E", {"a": 1})

    written = event.to_json()

    assert written == {
        "seq": 7,
        "t": 12.5,
        "type": "x.y",
        "entity": "E",
        "payload": {"a": 1},
    }
    assert json.loads(json.dumps(written)) == written


# --- saved and read back ---------------------------------------------------------------------


def a_full_queue() -> EventQueue:
    """A queue with events at three minutes, one of them dropped.

    "first" and "second" are at one minute, and come out in that order because
    "second" was given the later order; "third" is at a later minute still.
    """
    queue = EventQueue()
    queue.push(a_draft(3.0, "third"))
    queue.push(a_draft(1.0, "first", "x.a"))
    queue.push(a_draft(1.0, "second", "x.b"), order=5, tag="b1")
    queue.push(a_draft(2.0, "never", "x.c"), tag="gone")
    queue.cancel("gone")
    return queue


def saved_queue() -> dict[str, object]:
    """What the full queue wrote, after JSON has had it."""
    return json.loads(json.dumps(a_full_queue().to_json()))


def test_a_queue_is_saved_and_read_back_with_its_order_and_its_drops() -> None:
    read_back = EventQueue.from_json(saved_queue())

    assert len(read_back) == 3
    assert drained(read_back) == ["first", "second", "third"]


def test_a_queue_read_back_goes_on_numbering_where_it_stopped() -> None:
    read_back = EventQueue.from_json(saved_queue())
    read_back.push(a_draft(0.5, "new", "x.a"))
    serials = [entry.serial for entry in read_back]

    assert max(serials) == 5
    assert drained(read_back) == ["new", "first", "second", "third"]


def test_a_queue_read_back_still_knows_what_may_be_dropped() -> None:
    read_back = EventQueue.from_json(saved_queue())
    read_back.cancel("b1")

    assert drained(read_back) == ["first", "third"]


def test_a_queue_is_not_read_from_something_that_is_not_an_object() -> None:
    with pytest.raises(BrokenState, match="queue of events still to come"):
        EventQueue.from_json([1, 2, 3])


# Where a saved queue is broken, and the words the kernel says of it.
#
# Each break is a path into the saved queue, what is put there (`MISSING`
# takes what is there away), and what the kernel has to say: the place, by name.
FIRST = ("entries", 0)
ITS_EVENT = (*FIRST, "event")
ONE = "an event still to come"
BREAKS: dict[str, tuple[Path, object, str]] = {
    "the queue has no serial": (("serial",), MISSING, "the queue has no serial in the saved state"),
    "the serial is not whole": (("serial",), 3.5, "the serial of the queue is 3.5"),
    "the serial is a text": (("serial",), "3", "the serial of the queue is '3'"),
    "the dropped tags are not there": (
        ("cancelled",),
        MISSING,
        "the queue has no cancelled in the saved state",
    ),
    "the dropped tags are not an array": (
        ("cancelled",),
        "b1",
        "the dropped tags is 'b1' in the saved state; it has to be an array",
    ),
    "a dropped tag is not a text": (
        ("cancelled",),
        [1],
        "a dropped tag is 1 in the saved state; it has to be a text",
    ),
    "the entries are not there": (("entries",), MISSING, "the queue has no entries"),
    "the entries are not an array": (
        ("entries",),
        {},
        "the events still to come is {} in the saved state; it has to be an array",
    ),
    "an entry is not an object": (
        ("entries",),
        [1],
        f"{ONE} is 1 in the saved state; it has to be an object",
    ),
    "an entry has no order": ((*FIRST, "order"), MISSING, f"{ONE} has no order"),
    "an order is not whole": ((*FIRST, "order"), "1", f"the order of {ONE} is '1'"),
    "an entry has no serial": ((*FIRST, "serial"), MISSING, f"{ONE} has no serial"),
    "a serial is not whole": (
        (*FIRST, "serial"),
        None,
        f"the serial number of {ONE} is None in the saved state",
    ),
    "an entry has no tag": ((*FIRST, "tag"), MISSING, f"{ONE} has no tag"),
    "a tag is not a text": (
        (*FIRST, "tag"),
        7,
        f"the tag of {ONE} is 7 in the saved state; it is a text or nothing",
    ),
    "an entry has no event": ((*FIRST, "event"), MISSING, f"{ONE} has no event"),
    "an event is not an object": (
        (*FIRST, "event"),
        [],
        f"the event of {ONE} is [] in the saved state; it has to be an object",
    ),
    "an event has no minute": (
        (*ITS_EVENT, "t"),
        MISSING,
        f"{ONE} has no t in the saved state",
    ),
    "a minute is not a number": (
        (*ITS_EVENT, "t"),
        "soon",
        f"the minute of {ONE} is 'soon' in the saved state; it has to be a finite number",
    ),
    "a minute is missing": (
        (*ITS_EVENT, "t"),
        None,
        f"the minute of {ONE} is None in the saved state; it has to be a finite number",
    ),
    "an event has no type": ((*ITS_EVENT, "type"), MISSING, f"{ONE} has no type"),
    "a type is not a text": (
        (*ITS_EVENT, "type"),
        3,
        f"the type of {ONE} is 3 in the saved state; it has to be a text",
    ),
    "an event has no entity": ((*ITS_EVENT, "entity"), MISSING, f"{ONE} has no entity"),
    "an entity is not a text": (
        (*ITS_EVENT, "entity"),
        True,
        f"the entity of {ONE} is True in the saved state; it has to be a text",
    ),
    "an event has no payload": ((*ITS_EVENT, "payload"), MISSING, f"{ONE} has no payload"),
    "a payload is not an object": (
        (*ITS_EVENT, "payload"),
        [],
        f"the payload of {ONE} is [] in the saved state; it has to be an object",
    ),
}


@pytest.mark.parametrize("what", sorted(BREAKS))
def test_a_saved_queue_that_is_not_what_was_saved_is_said_by_name(what: str) -> None:
    saved = saved_queue()
    path, value, said = BREAKS[what]
    break_at(saved, path, value)

    with pytest.raises(BrokenState) as caught:
        EventQueue.from_json(saved)

    assert said in str(caught.value)
