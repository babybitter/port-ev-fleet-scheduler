"""The scenarios the tests of the evaluation run on.

The thirty scenarios of the data set are read the way the worker hands a
scenario to the kernel: through the scenario contract. The reference results
that go with them are in the ``tables`` fixture of the repository root.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from portev.sim import SimScenario
from tests.support.fleet_run import the_scenarios


@pytest.fixture(scope="session")
def fleet_scenarios(tables: Mapping[str, list[dict[str, str]]]) -> list[SimScenario]:
    """Every scenario of the data set, S001 first."""
    return the_scenarios(tables)
