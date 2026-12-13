"""The chargers, the stations that limit them, and the minutes a charger is there to be used.

Ported from the prototype: the length of a charge in ``_charge_candidates`` of
``prototype/engine.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

from portev.domain._values import require_positive, require_text
from portev.domain.energy import charge_minutes
from portev.domain.errors import InvariantBroken
from portev.domain.units import KilowattHours, Kilowatts, Minutes
from portev.domain.windows import Window


@dataclass(frozen=True, slots=True)
class ChargingStation:
    """What limits the power the chargers at one node draw together."""

    station_id: str
    node_id: str
    max_power_kw: Kilowatts

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "station_id", self.station_id)
        require_text(self.name, "id_not_blank", "node_id", self.node_id)
        require_positive(self.name, "power_positive", "max_power_kw", self.max_power_kw)

    @property
    def name(self) -> str:
        """How the station is named in what the kernel says of it."""
        return f"station {self.station_id}"


@dataclass(frozen=True, slots=True)
class Charger:
    """One place to charge, at a node, with the minutes of the shift at which it is there."""

    charger_id: str
    station_id: str
    node_id: str
    power_kw: Kilowatts
    available_from_min: Minutes
    available_to_min: Minutes

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "charger_id", self.charger_id)
        require_text(self.name, "id_not_blank", "station_id", self.station_id)
        require_text(self.name, "id_not_blank", "node_id", self.node_id)
        require_positive(self.name, "power_positive", "power_kw", self.power_kw)
        if not (self.available_from_min >= 0.0 and self.available_to_min > self.available_from_min):
            raise InvariantBroken(
                self.name,
                "window",
                f"it is available from {self.available_from_min} to {self.available_to_min};"
                " from 0 or later, and until after that",
            )

    @property
    def name(self) -> str:
        """How the charger is named in what the kernel says of it."""
        return f"charger {self.charger_id}"

    @property
    def window(self) -> Window:
        """The minutes at which the charger is there to be used."""
        return Window(self.available_from_min, self.available_to_min)

    def minutes_to_deliver(self, energy_kwh: KilowattHours) -> Minutes:
        """How long this charger takes to deliver `energy_kwh`."""
        return charge_minutes(energy_kwh, self.power_kw)

    def can_serve(self, session: Window) -> bool:
        """True when a charging session occupying `session` lies inside the charger's minutes."""
        return self.window.covers(session)
