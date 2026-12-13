"""The measures of the domain, each a type of its own.

They are the units of the columns of the data set and of the contract: a time is
a minute from the start of the shift, a distance is a kilometre, energy is in
kilowatt hours, power in kilowatts, and SOC is a percentage from 0 to 100.

A measure is a ``float`` at run time, and costs nothing. To the type checker it
is a type of its own, so a value of one measure is refused where another is
asked for: kilometres where minutes are, kilowatt hours where a percentage is.
"""

from typing import Final, NewType

Minutes = NewType("Minutes", float)
"""A moment of the shift, or a length of time, in minutes."""

Kilometres = NewType("Kilometres", float)

KilowattHours = NewType("KilowattHours", float)

KilowattHoursPerKilometre = NewType("KilowattHoursPerKilometre", float)
"""Energy used per kilometre: of the vehicle while it drives empty, of the task while loaded."""

Kilowatts = NewType("Kilowatts", float)

Percent = NewType("Percent", float)
"""SOC, from 0 to 100."""

MINUTES_PER_HOUR: Final[float] = 60.0
WHOLE_PERCENT: Final[float] = 100.0
