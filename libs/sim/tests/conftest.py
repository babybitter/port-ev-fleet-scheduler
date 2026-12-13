"""The scenarios the tests of the simulation kernel run on.

The toy scenario is small enough to hold in the head. S003 is the worked
example of the chain document, read the way the API hands a scenario to the
worker: through the scenario contract.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from portev.sim import SimScenario, load_scenario
from tests.support.scenarios import contract_of
from tests.support.toy_world import small_scenario


@pytest.fixture
def toy() -> SimScenario:
    return small_scenario()


@pytest.fixture(scope="session")
def s003(tables: Mapping[str, list[dict[str, str]]]) -> SimScenario:
    return load_scenario(contract_of("S003", tables))
