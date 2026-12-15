"""Conformance and entry-point discovery tests for the example EDF charging plugin."""

from __future__ import annotations

import importlib
import importlib.metadata
import sys
from pathlib import Path

import pytest

from portev.charging.conformance import assert_optimizer_conformance
from portev.charging.registry import ChargingRegistry

EXAMPLE_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = EXAMPLE_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

plugin_pkg = importlib.import_module("portev_edf_plugin")
EarliestDeadlineFirstOptimizer = plugin_pkg.EarliestDeadlineFirstOptimizer
entry_point_config = plugin_pkg.entry_point_config
register = plugin_pkg.register


def test_example_edf_plugin_passes_official_conformance_suite() -> None:
    plans = assert_optimizer_conformance(EarliestDeadlineFirstOptimizer)
    assert plans["standard"].algorithm.name == "example_edf"
    assert plans["standard"].metrics.reserve_violations == 0
    assert len(plans["standard"].sessions) >= 1


def test_example_edf_plugin_registers_and_discovers_via_entry_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert entry_point_config().is_file()

    reg = ChargingRegistry(discover_entry_points=False)
    register(reg)
    opt = reg.create("example_edf")
    assert isinstance(opt, EarliestDeadlineFirstOptimizer)

    # Simulate third-party entry-point discovery without mutating global site-packages.
    fake_ep = importlib.metadata.EntryPoint(
        name="example_edf",
        value="portev_edf_plugin.plugin:EarliestDeadlineFirstOptimizer",
        group="portev.charging_optimizers",
    )
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda *, group: (fake_ep,))
    fresh = ChargingRegistry(discover_entry_points=True)
    discovered = fresh.create("example_edf")
    assert isinstance(discovered, EarliestDeadlineFirstOptimizer)
