"""What the type checker is to insist on for the measures. Nothing here runs.

pytest does not collect this file; ``pyright`` goes over it with the rest. Each
``# pyright: ignore`` below has to be needed, because the file asks pyright to
fail when one is not. So a measure that stops being refused where another is
asked for is caught here.
"""

# pyright: reportUnnecessaryTypeIgnoreComment=error

from portev.domain import (
    Charger,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    Minutes,
    Percent,
    charge_minutes,
    charged_kwh,
    leg_energy_kwh,
    soc_to_kwh,
)

# Each measure where it is asked for.
charge_minutes(KilowattHours(10.0), Kilowatts(60.0))
charged_kwh(Kilowatts(60.0), Minutes(10.0))
leg_energy_kwh(Kilometres(2.0), KilowattHoursPerKilometre(2.5))
soc_to_kwh(Percent(15.0), KilowattHours(137.41))
Charger("C", "ST", "N06", Kilowatts(60.0), Minutes(0.0), Minutes(480.0))

# Another measure where one is asked for.
charge_minutes(Minutes(10.0), Kilowatts(60.0))  # pyright: ignore[reportArgumentType]
charge_minutes(KilowattHours(10.0), KilowattHours(60.0))  # pyright: ignore[reportArgumentType]
charged_kwh(Kilowatts(60.0), KilowattHours(10.0))  # pyright: ignore[reportArgumentType]
leg_energy_kwh(Kilometres(2.0), Kilometres(2.5))  # pyright: ignore[reportArgumentType]
soc_to_kwh(KilowattHours(15.0), KilowattHours(137.41))  # pyright: ignore[reportArgumentType]
soc_to_kwh(Percent(15.0), Percent(137.41))  # pyright: ignore[reportArgumentType]
Charger("C", "ST", "N06", Kilometres(60.0), Minutes(0.0), Minutes(480.0))  # pyright: ignore[reportArgumentType]
Charger("C", "ST", "N06", Kilowatts(60.0), KilowattHours(0.0), Minutes(480.0))  # pyright: ignore[reportArgumentType]
