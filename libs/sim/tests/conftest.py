"""The scenarios the tests of the simulation kernel run on.

The toy scenario is small enough to hold in the head. S003 is the worked
example of the chain document, read the way the API hands a scenario to the
worker: through the scenario contract. The thirty scenarios of the data set
are there for the tests of the world of vehicles, tasks and chargers, which
need real distances, real batteries and real queues.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest

from portev.sim import SimScenario, load_scenario
from tests.support.scenarios import SCENARIO_IDS, contract_of
from tests.support.toy_world import small_scenario


@pytest.fixture
def toy() -> SimScenario:
    return small_scenario()


@pytest.fixture(scope="session")
def s003(tables: Mapping[str, list[dict[str, str]]]) -> SimScenario:
    return load_scenario(contract_of("S003", tables))


@pytest.fixture(scope="session")
def fleet_scenarios(tables: Mapping[str, list[dict[str, str]]]) -> list[SimScenario]:
    """Every scenario of the data set, S001 first.

    Each is read as the worker hands a scenario to the kernel.
    """
    return [load_scenario(contract_of(scenario_id, tables)) for scenario_id in SCENARIO_IDS]
