"""A vehicle: its battery, what it uses per kilometre, and where it stands at one moment.

Ported from the prototype: ``_vehicle_state`` of ``prototype/engine.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

from portev.domain._values import require_measure, require_positive, require_text
from portev.domain.energy import kwh_to_soc, soc_to_kwh
from portev.domain.errors import InvariantBroken
from portev.domain.units import KilowattHours, KilowattHoursPerKilometre, Minutes, Percent


@dataclass(frozen=True, slots=True)
class Vehicle:
    """What a vehicle is. Where it is and how full it is belongs to `VehicleState`."""

    vehicle_id: str
    initial_node: str
    initial_soc_pct: Percent
    battery_capacity_kwh: KilowattHours
    reserve_soc_pct: Percent
    """SOC a vehicle must never drop below while working."""
    charge_threshold_pct: Percent
    """SOC at or below which a vehicle needs to charge."""
    charge_target_pct: Percent
    """SOC charged up to when there is no reason to charge further."""
    empty_kwh_per_km: KilowattHoursPerKilometre

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "vehicle_id", self.vehicle_id)
        require_text(self.name, "id_not_blank", "initial_node", self.initial_node)
        require_positive(
            self.name, "capacity_positive", "battery_capacity_kwh", self.battery_capacity_kwh
        )
        for field, value in (
            ("initial_soc_pct", self.initial_soc_pct),
            ("reserve_soc_pct", self.reserve_soc_pct),
            ("charge_threshold_pct", self.charge_threshold_pct),
            ("charge_target_pct", self.charge_target_pct),
        ):
            if not (0.0 <= value <= 100.0):
                raise InvariantBroken(
                    self.name, "soc_range", f"{field} is {value}; it is between 0 and 100"
                )
        if not (
            self.reserve_soc_pct <= self.charge_threshold_pct
            and self.charge_threshold_pct <= self.charge_target_pct
        ):
            raise InvariantBroken(
                self.name,
                "soc_order",
                f"its reserve is {self.reserve_soc_pct}, its threshold"
                f" {self.charge_threshold_pct} and its target {self.charge_target_pct};"
                " the reserve is the lowest and the target the highest",
            )
        require_measure(
            self.name, "consumption_non_negative", "empty_kwh_per_km", self.empty_kwh_per_km
        )

    @property
    def name(self) -> str:
        """How the vehicle is named in what the kernel says of it."""
        return f"vehicle {self.vehicle_id}"

    def initial_state(self) -> VehicleState:
        """The vehicle as the scenario starts: where it is put, with what it starts with."""
        return VehicleState(self, self.initial_node, self.initial_soc_pct, Minutes(0.0))

    def soc_kwh_at(self, soc_pct: Percent) -> KilowattHours:
        return soc_to_kwh(soc_pct, self.battery_capacity_kwh)

    def soc_pct_at(self, soc_kwh: KilowattHours) -> Percent:
        return kwh_to_soc(soc_kwh, self.battery_capacity_kwh)

    @property
    def reserve_kwh(self) -> KilowattHours:
        """Energy that stays in the battery, whatever the vehicle does."""
        return soc_to_kwh(self.reserve_soc_pct, self.battery_capacity_kwh)

    @property
    def target_kwh(self) -> KilowattHours:
        """Energy in the battery at the SOC charged up to."""
        return soc_to_kwh(self.charge_target_pct, self.battery_capacity_kwh)


@dataclass(frozen=True, slots=True)
class VehicleState:
    """A vehicle at one moment of the shift."""

    vehicle: Vehicle
    node_id: str
    soc_pct: Percent
    available_from_min: Minutes
    """The first minute at which the vehicle can be given something to do."""

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "node_id", self.node_id)
        if not 0.0 <= self.soc_pct <= 100.0:
            raise InvariantBroken(
                self.name, "soc_range", f"soc_pct is {self.soc_pct}; it is between 0 and 100"
            )
        if not self.available_from_min >= 0.0:
            raise InvariantBroken(
                self.name,
                "times_non_negative",
                f"it is free from {self.available_from_min}; that is 0 or later",
            )

    @property
    def name(self) -> str:
        return self.vehicle.name

    @property
    def soc_kwh(self) -> KilowattHours:
        """Energy in the battery."""
        return self.vehicle.soc_kwh_at(self.soc_pct)

    @property
    def reserve_kwh(self) -> KilowattHours:
        return self.vehicle.reserve_kwh

    def can_use(self, energy_kwh: KilowattHours) -> bool:
        """True when the vehicle still has its reserve after spending `energy_kwh`."""
        return self.soc_kwh - energy_kwh >= self.reserve_kwh

    def soc_after_using(self, energy_kwh: KilowattHours) -> float:
        """The SOC after spending `energy_kwh`, told as it is, also below the reserve or below 0."""
        return self.vehicle.soc_pct_at(KilowattHours(self.soc_kwh - energy_kwh))

    def needs_charge(self) -> bool:
        """True when the SOC has come down to the threshold at which the vehicle needs to charge."""
        return self.soc_pct <= self.vehicle.charge_threshold_pct

    def energy_to_reach(self, soc_pct: Percent) -> KilowattHours:
        """Energy to charge to get to `soc_pct`; nothing when the vehicle is there already.

        It is how long a charger has to run, not what to add to the energy the
        battery holds: the two together can come to a rounding error more than
        the level, which at a full battery is more than the battery holds. To
        charge up to a level, `charged_to` is given the energy of that level.
        """
        if not 0.0 <= soc_pct <= 100.0:
            raise InvariantBroken(
                self.name, "soc_range", f"the SOC asked for is {soc_pct}; it is between 0 and 100"
            )
        return KilowattHours(max(0.0, self.vehicle.soc_kwh_at(soc_pct) - self.soc_kwh))

    def charged_to(self, soc_kwh: KilowattHours, *, free_at_min: Minutes) -> VehicleState:
        """The vehicle after charging up to `soc_kwh`, free again from `free_at_min`.

        A level the battery holds already leaves it as it is, beyond when it is
        free: charging takes nothing out. A level above what it can hold is
        refused, as no vehicle is ever above a full battery.
        """
        if free_at_min < self.available_from_min:
            raise InvariantBroken(
                self.name,
                "time_goes_forward",
                f"it is free from {self.available_from_min} and cannot be free from {free_at_min}",
            )
        if soc_kwh <= self.soc_kwh:
            return VehicleState(self.vehicle, self.node_id, self.soc_pct, free_at_min)
        return VehicleState(
            self.vehicle, self.node_id, self.vehicle.soc_pct_at(soc_kwh), free_at_min
        )
