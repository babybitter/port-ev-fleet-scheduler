"""Breaking a saved state at one place, to see that the kernel says where.

A saved state is read back with no trust. The tests of that take a state the
kernel wrote, change one thing in it, and look for the ``BrokenState`` that
names the place. This puts the change where a path says: a value is replaced,
or taken away.
"""

from __future__ import annotations

from collections.abc import Sequence

MISSING = object()
"""The value that takes away what a path leads to."""

Path = Sequence[str | int]

Inside = dict[str, object] | list[object]
"""What a step of a path can lead to: an object of JSON, or an array of it."""


def break_at(saved: dict[str, object], path: Path, value: object) -> None:
    """Put `value` where `path` leads in `saved`; take what is there away when it is `MISSING`."""
    node: Inside = saved
    for step in path[:-1]:
        node = _inside(node, step)
    last = path[-1]
    if isinstance(last, str):
        if not isinstance(node, dict):
            raise TypeError(f"{last} is looked for in {node!r}, which is not an object")
        if value is MISSING:
            del node[last]
        else:
            node[last] = value
    elif not isinstance(node, list):
        raise TypeError(f"{last} is looked for in {node!r}, which is not an array")
    elif value is MISSING:
        del node[last]
    else:
        node[last] = value


def _inside(node: Inside, step: str | int) -> Inside:
    """What `step` leads to in `node`."""
    if isinstance(step, str):
        if not isinstance(node, dict):
            raise TypeError(f"{step} is looked for in {node!r}, which is not an object")
        found = node[step]
    else:
        if not isinstance(node, list):
            raise TypeError(f"{step} is looked for in {node!r}, which is not an array")
        found = node[step]
    if not isinstance(found, dict) and not isinstance(found, list):
        raise TypeError(f"{step} leads to {found!r}, which is neither an object nor an array")
    return found
