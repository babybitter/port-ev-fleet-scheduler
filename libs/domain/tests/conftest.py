"""The entities of the worked example, on their own and in their scenario.

The data set itself is read by the fixtures of the repository root, which every
test in the workspace can use. The literal values are those of the worked
example of the chain document, which is taken from scenario S003.
"""

from collections.abc import Callable

import pytest

from portev.domain import Charger, Scenario, Task, Vehicle, VehicleState
from tests.support.scenarios import TASK, VEHICLE


@pytest.fixture(scope="session")
def s003(scenario_of: Callable[[str], Scenario]) -> Scenario:
    return scenario_of("S003")


@pytest.fixture
def t018(s003: Scenario) -> Task:
    return s003.tasks["S003-T018"]


@pytest.fixture
def v01(s003: Scenario) -> Vehicle:
    return s003.vehicles["S003-V01"]


@pytest.fixture
def c02(s003: Scenario) -> Charger:
    return s003.chargers["S003-C02"]


@pytest.fixture
def a_task() -> Task:
    """The task of the worked example, on its own, apart from any scenario."""
    return Task(**TASK)


@pytest.fixture
def a_vehicle() -> Vehicle:
    """The vehicle of the worked example, on its own."""
    return Vehicle(**VEHICLE)


@pytest.fixture
def a_state(a_vehicle: Vehicle) -> VehicleState:
    return a_vehicle.initial_state()
