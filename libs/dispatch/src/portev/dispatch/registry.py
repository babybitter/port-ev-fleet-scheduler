"""The policies by name.

A run names the policy it is started with, as a session's configuration does,
and the worker looks the name up here. Registering is explicit, where a policy
is defined: nothing is found by searching the packages, so a policy takes part
in a run only because it was asked for by name.
"""

from __future__ import annotations

from collections.abc import Callable

from portev.sim.decisions import Dispatcher

Maker = Callable[[], Dispatcher]
"""What makes a policy ready to be asked: takes nothing, as a policy's options come with the run."""


class UnknownPolicy(KeyError):
    """No policy is registered under a name."""

    def __init__(self, name: str, known: tuple[str, ...]) -> None:
        super().__init__(name)
        self.name = name
        self.known = known

    def __str__(self) -> str:
        return f"no policy is registered as {self.name!r}; those that are: {', '.join(self.known)}"


class Registry:
    """The policies that can be started by name."""

    def __init__(self) -> None:
        self._makers: dict[str, Maker] = {}

    def register[M: Maker](self, name: str) -> Callable[[M], M]:
        """Keep the policy `maker` makes under `name`.

        A name is had by one policy: registering a name that is taken is
        refused, so that two policies cannot answer to one name in different
        parts of a system. What is registered is given back as it was, so that
        a policy class registered under its own name keeps being a class.
        """
        if not name:
            raise ValueError("a policy is registered under a name, and not under nothing")
        if name in self._makers:
            raise ValueError(f"a policy is registered as {name!r} already")

        def keep(maker: M) -> M:
            self._makers[name] = maker
            return maker

        return keep

    def names(self) -> tuple[str, ...]:
        """Every name a policy can be started by, in order."""
        return tuple(sorted(self._makers))

    def make(self, name: str) -> Dispatcher:
        """A policy made afresh to be asked in a run.

        A policy keeps what it answers between two decision points, so two
        runs never share one.
        """
        maker = self._makers.get(name)
        if maker is None:
            raise UnknownPolicy(name, self.names())
        policy = maker()
        if policy.name != name:
            raise UnknownPolicy(name, self.names())
        return policy


POLICIES = Registry()
"""The policies of this system."""


def register[M: Maker](name: str) -> Callable[[M], M]:
    return POLICIES.register(name)


def names() -> tuple[str, ...]:
    return POLICIES.names()


def make(name: str) -> Dispatcher:
    return POLICIES.make(name)
