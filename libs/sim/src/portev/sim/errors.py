"""What the simulation refuses, and where it cannot go on.

Whether an action can be carried out is not raised here: it is an answer, and
the kernel gives it as a value (``Refused`` in ``actions``), so that a policy
learns why and tries another. What is raised is what should never have
happened: an entity asked to change from a state it is not in, a saved state
that is not what this kernel wrote, a policy that is asked and never stops.
"""

from __future__ import annotations


class SimError(Exception):
    """What the simulation kernel refuses, or the point at which it cannot go on."""


class IllegalTransition(SimError):
    """An entity cannot go from the state it is in to the one it is asked for.

    `entity` names the entity with its identifier, `rule` names the rule that
    is broken, the way the domain kernel names its rules.
    """

    def __init__(self, entity: str, rule: str, detail: str) -> None:
        super().__init__(f"{entity} breaks {rule}: {detail}")
        self.entity = entity
        self.rule = rule


class BrokenState(SimError):
    """A saved state cannot be read back: it was not written by this version of
    the kernel, or it does not belong to the scenario it is read with."""


class TimeGoesBack(SimError):
    """The clock was asked to go to a minute it has left behind."""


class RunIsOver(SimError):
    """Something was asked of a run that has finished."""


class DecisionLoopRanAway(SimError):
    """A policy went on handing out actions at one decision point past every bound.

    An action that is refused leaves the state as it was, so a policy that
    hands out the same action again would be asked forever. The kernel counts
    what a policy hands out at one decision point, refused or not, and stops.
    """

    def __init__(self, trigger: str, at_min: float, limit: int) -> None:
        super().__init__(
            f"The policy handed out more than {limit} actions at the decision point"
            f" of {trigger} at minute {at_min}"
        )
        self.trigger = trigger
        self.at_min = at_min
        self.limit = limit
