"""What the kernel refuses, and the one way of saying it.

Everything the kernel raises on purpose is defined here. Whether a vehicle can
afford a task is not a refusal: it is an answer, and the kernel gives it as a
value.
"""

from __future__ import annotations


class DomainError(ValueError):
    """A rule of the domain was broken. A ``ValueError``, so that it counts as bad input."""


class InvariantBroken(DomainError):
    """An entity cannot be made out of the values it was given.

    `entity` names the entity, with its identifier. `rule` names the rule that
    is broken: by the name of the constraint that keeps it on the tables of the
    database where there is one, and by a name of the kernel's own otherwise.
    """

    def __init__(self, entity: str, rule: str, detail: str) -> None:
        super().__init__(f"{entity} breaks {rule}: {detail}")
        self.entity = entity
        self.rule = rule


class NoRoute(DomainError, LookupError):
    """The travel matrix says nothing about going from one node to another."""
