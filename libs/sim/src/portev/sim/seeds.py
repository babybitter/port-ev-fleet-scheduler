"""The randomness of a run, by name, from one seed.

Everything in a run that is left to chance comes from here: how a policy
breaks a tie, the seed a solver is given, the moves a policy in training
explores. A run started twice with the same seed draws the same numbers, and a
run resumed from a saved state goes on drawing the numbers it would have drawn.

The seed of the scenario is another seed. It made the tasks, the vehicles and
the roads, and every policy compared on the scenario has the same; this one is
the seed of the run.

The streams are kept apart by name so that what one draws does not depend on
how much another has drawn: a policy that stops asking for its tie-break
leaves the solver's stream where it was.
"""

from __future__ import annotations

import random
from typing import Any

from portev.sim._json import field_of, mapping, sequence, whole
from portev.sim.errors import BrokenState

_MASK = 0xFFFFFFFFFFFFFFFF
LARGEST_SEED = _MASK
"""A seed is 64 bits. The arithmetic that mixes a root with a name keeps 64 bits,
so a wider root would be another root's twin."""

# The golden ratio and the FNV offset basis and prime: nothing up the sleeves,
# only numbers that mix a seed with a name without patterns.
_GOLDEN = 0x9E3779B97F4A7C15
_FNV_OFFSET = 0xCBF29CE484222325
_FNV_PRIME = 0x100000001B3


def derived(root: int, name: str) -> int:
    """The seed of the stream called `name`, from the `root` seed.

    The name is hashed the way FNV-1a hashes, and not with ``hash``: the hash
    of a text in Python differs from one run of the interpreter to the next.
    """
    return (_checked(root) * _GOLDEN + _mixed(name)) & _MASK


def _checked(root: int) -> int:
    if not 0 <= root <= LARGEST_SEED:
        raise ValueError(f"A seed is 64 bits, from 0 to {LARGEST_SEED}; {root} is outside")
    return root


def _mixed(name: str) -> int:
    if not name:
        raise ValueError("A stream of randomness has to have a name")
    mixed = _FNV_OFFSET
    for byte in name.encode("utf-8"):
        mixed = ((mixed ^ byte) * _FNV_PRIME) & _MASK
    return mixed


class Seeds:
    """The named streams of randomness of one run."""

    __slots__ = ("_streams", "root")

    def __init__(self, root: int) -> None:
        self.root = _checked(root)
        self._streams: dict[str, random.Random] = {}

    def stream(self, name: str) -> random.Random:
        """The stream called `name`, made from the root seed the first time it is asked for."""
        if name not in self._streams:
            self._streams[name] = random.Random(derived(self.root, name))
        return self._streams[name]

    def to_json(self) -> dict[str, object]:
        streams: list[dict[str, object]] = []
        for name in sorted(self._streams):
            version, words, gauss = self._streams[name].getstate()
            streams.append({"name": name, "version": version, "words": list(words), "gauss": gauss})
        return {"root": self.root, "streams": streams}

    @classmethod
    def from_json(cls, data: object) -> Seeds:
        saved = mapping(data, "the seeds")
        root = whole(field_of(saved, "root", "the seeds"), "the root seed")
        if not 0 <= root <= LARGEST_SEED:
            raise BrokenState(
                f"the root seed is {root} in the saved state; a seed is 64 bits,"
                f" from 0 to {LARGEST_SEED}"
            )
        seeds = cls(root)
        for item in sequence(field_of(saved, "streams", "the seeds"), "the streams of randomness"):
            seeds._streams[_name_of(item)] = _restored_stream(item)
        return seeds


def _name_of(item: object) -> str:
    name = field_of(mapping(item, "a stream of randomness"), "name", "a stream")
    if not isinstance(name, str) or not name:
        raise BrokenState(
            f"the name of a stream of randomness is {name!r} in the saved state; it is a text"
        )
    return name


def _restored_stream(item: object) -> random.Random:
    """A stream put back where it was, from the state the generator tells of itself."""
    stream = mapping(item, "a stream of randomness")

    def kept(name: str, what: str) -> object:
        return field_of(stream, name, f"the {what} of a stream")

    words = tuple(
        whole(word, "a word of a stream's state")
        for word in sequence(kept("words", "words"), "the words of a stream's state")
    )
    state: Any = (
        whole(kept("version", "version"), "the version of a stream's state"),
        words,
        kept("gauss", "gauss"),
    )
    generator = random.Random(0)
    try:
        generator.setstate(state)
    except (TypeError, ValueError, OverflowError) as error:
        raise BrokenState(
            f"the state of a stream of randomness in the saved state cannot be set: {error}"
        ) from error
    return generator
