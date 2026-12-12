"""What can be wrong with a data pack, and the errors the import raises."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    """One thing wrong with a pack: which rule, the table and row it concerns, and what it is."""

    rule: str
    table: str
    key: str
    message: str

    def __str__(self) -> str:
        where = f"{self.table} {self.key}".strip()
        return f"{self.rule} {where}: {self.message}"


class PackError(Exception):
    """The directory is not a data pack, or a file of it cannot be read at all."""


class PackInvalid(Exception):
    """The pack breaks its rules; nothing is written."""

    def __init__(self, issues: Sequence[Issue]) -> None:
        super().__init__(f"{len(issues)} problem(s) in the pack; nothing was written")
        self.issues = tuple(issues)


class PackConflict(Exception):
    """A scenario of the pack is in the database and did not come from a data pack."""

    def __init__(self, scenario_ids: Iterable[str]) -> None:
        self.scenario_ids = tuple(scenario_ids)
        super().__init__(
            "in the database and not imported from a pack: " + ", ".join(self.scenario_ids)
        )
