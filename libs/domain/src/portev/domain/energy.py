"""The energy model: what a trip costs, how the energy in a battery and its SOC
are the same thing told two ways, and how long charging takes.

Ported from the prototype: the energy a vehicle starts with (``_vehicle_state``
of ``prototype/engine.py``) and the length of a charge (``_charge_candidates``
of the same file).

Energy is proportional to distance, and charging is linear: the same power from
empty to full. Battery temperature, the fall of power at a high SOC and ageing
are not in the model, as the baseline document says of its first version.
"""

from __future__ import annotations

from portev.domain.errors import DomainError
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


def leg_energy_kwh(distance_km: Kilometres, kwh_per_km: KilowattHoursPerKilometre) -> KilowattHours:
    """Energy of driving `distance_km` at `kwh_per_km`."""
    return KilowattHours(distance_km * kwh_per_km)


def soc_to_kwh(soc_pct: Percent, capacity_kwh: KilowattHours) -> KilowattHours:
    """Energy in a battery of `capacity_kwh` that is at `soc_pct`.

    A full battery is exactly its capacity. Worked out like every other level,
    it comes back that and a rounding error more for many capacities, and that
    again as a level is above 100: no state a vehicle can be in.
    """
    if soc_pct == WHOLE_PERCENT:
        return capacity_kwh
    return KilowattHours(capacity_kwh * soc_pct / WHOLE_PERCENT)


def kwh_to_soc(kwh: KilowattHours, capacity_kwh: KilowattHours) -> Percent:
    """Where a battery of `capacity_kwh` stands at `kwh`.

    It is told as it is, also outside 0 and 100: it is for an estimate. A state
    of a vehicle is not allowed outside them.
    """
    return Percent(kwh / capacity_kwh * WHOLE_PERCENT)


def charge_minutes(energy_kwh: KilowattHours, power_kw: Kilowatts) -> Minutes:
    """How long a charger at `power_kw` takes to deliver `energy_kwh`."""
    if not (energy_kwh >= 0.0 and power_kw > 0.0):
        raise DomainError(
            f"Charging {energy_kwh} kWh at {power_kw} kW has no length:"
            " the energy has to be 0 or more and the power more than 0."
        )
    return Minutes(energy_kwh / power_kw * MINUTES_PER_HOUR)


def charged_kwh(power_kw: Kilowatts, minutes: Minutes) -> KilowattHours:
    """What a charger at `power_kw` delivers in `minutes`."""
    if not (minutes >= 0.0 and power_kw > 0.0):
        raise DomainError(
            f"Charging for {minutes} minutes at {power_kw} kW delivers nothing to speak of:"
            " the time has to be 0 or more and the power more than 0."
        )
    return KilowattHours(power_kw * minutes / MINUTES_PER_HOUR)
