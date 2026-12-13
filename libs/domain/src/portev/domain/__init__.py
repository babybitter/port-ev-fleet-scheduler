"""The domain kernel: entities, units, invariants and the energy model.

Pure Python, with no I/O and no dependency: it computes, and reads, writes and
reaches nothing. ``libs/domain/tests/test_purity.py`` holds it to that.
"""

from portev.domain.chargers import Charger, ChargingStation
from portev.domain.energy import (
    charge_minutes,
    charged_kwh,
    kwh_to_soc,
    leg_energy_kwh,
    soc_to_kwh,
)
from portev.domain.errors import DomainError, InvariantBroken, NoRoute
from portev.domain.network import (
    Edge,
    EdgeDirection,
    Leg,
    Node,
    TravelLeg,
    TravelMatrix,
    ZoneType,
)
from portev.domain.scenario import LoadRegime, Scenario
from portev.domain.tasks import LoadClass, Task
from portev.domain.trips import Execution, Trip, departure_for, empty_trip, estimate
from portev.domain.units import (
    MINUTES_PER_HOUR,
    WHOLE_PERCENT,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    Minutes,
    Percent,
)
from portev.domain.vehicles import Vehicle, VehicleState
from portev.domain.windows import Window

__all__ = [
    "MINUTES_PER_HOUR",
    "WHOLE_PERCENT",
    "Charger",
    "ChargingStation",
    "DomainError",
    "Edge",
    "EdgeDirection",
    "Execution",
    "InvariantBroken",
    "Kilometres",
    "KilowattHours",
    "KilowattHoursPerKilometre",
    "Kilowatts",
    "Leg",
    "LoadClass",
    "LoadRegime",
    "Minutes",
    "NoRoute",
    "Node",
    "Percent",
    "Scenario",
    "Task",
    "TravelLeg",
    "TravelMatrix",
    "Trip",
    "Vehicle",
    "VehicleState",
    "Window",
    "ZoneType",
    "charge_minutes",
    "charged_kwh",
    "departure_for",
    "empty_trip",
    "estimate",
    "kwh_to_soc",
    "leg_energy_kwh",
    "soc_to_kwh",
]
