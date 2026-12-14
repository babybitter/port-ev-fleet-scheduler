"""Exceptions raised by charging optimization plugins, registry, and validators."""

from __future__ import annotations


class ChargingError(Exception):
    """Base error for charging optimization and validation failures."""


class UnknownAlgorithmError(ChargingError, KeyError):
    """Raised when an optimizer name cannot be resolved from the registry or entry points."""

    def __init__(self, name: str, known: tuple[str, ...]) -> None:
        super().__init__(name)
        self.name = name
        self.known = known

    def __str__(self) -> str:
        available = ", ".join(self.known) if self.known else "<none>"
        return f"unknown charging algorithm {self.name!r}; registered: {available}"


class DuplicateAlgorithmError(ChargingError, ValueError):
    """Raised when registering an algorithm name that is already taken."""


class InvalidPluginOptionsError(ChargingError, ValueError):
    """Raised when plugin configuration fails the plugin's JSON Schema."""


class PlanValidationError(ChargingError, ValueError):
    """Raised when a ChargingPlan violates hard operational or safety constraints."""

    def __init__(self, violations: tuple[str, ...]) -> None:
        self.violations = violations
        super().__init__("; ".join(violations))
