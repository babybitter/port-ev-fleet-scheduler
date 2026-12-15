"""Example external charging optimizer plugin package (`example_edf`)."""

from __future__ import annotations

from pathlib import Path

from portev_edf_plugin.plugin import EarliestDeadlineFirstOptimizer

_PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def register(registry: object) -> None:
    """Register the example EDF plugin on a ``ChargingRegistry`` instance."""
    from portev.charging.registry import ChargingRegistry

    if isinstance(registry, ChargingRegistry):
        registry.register(EarliestDeadlineFirstOptimizer)


def entry_point_config() -> Path:
    """Return the path to this example package's ``pyproject.toml`` entry-point declaration."""
    return _PYPROJECT


__all__ = ["EarliestDeadlineFirstOptimizer", "entry_point_config", "register"]
