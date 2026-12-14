"""The scenario the tests of the worker run on."""

from __future__ import annotations

from typing import Any

import pytest

from tests.support.scenarios import contract_of

SCENARIO_ID = "S003"


@pytest.fixture(scope="session")
def the_scenario(tables: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """Scenario S003 of the data set, as the scenario contract writes it.

    It is what the API assembles for a run and hands to a worker.
    """
    return contract_of(SCENARIO_ID, tables)
