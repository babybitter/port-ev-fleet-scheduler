"""The measures: their number at run time, and a type of their own to the type checker.

The second half is checked by pyright on ``units_told_apart.py``. The test
here runs pyright on that file, so that a plain ``pytest`` proves it too.
"""

import json
import subprocess
import sys
from pathlib import Path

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

TOLD_APART = Path(__file__).with_name("units_told_apart.py")


def test_a_measure_is_its_number_and_costs_nothing() -> None:
    for measure in (
        Kilometres,
        KilowattHours,
        KilowattHoursPerKilometre,
        Kilowatts,
        Minutes,
        Percent,
    ):
        value = measure(12.5)

        assert value == 12.5
        assert type(value) is float


def test_an_hour_is_sixty_minutes_and_the_whole_is_a_hundred_percent() -> None:
    assert MINUTES_PER_HOUR == 60.0
    assert WHOLE_PERCENT == 100.0


def test_the_type_checker_tells_the_measures_apart() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pyright", "--outputjson", str(TOLD_APART)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    report = json.loads(result.stdout) if result.stdout.startswith("{") else {}

    assert result.returncode == 0, result.stdout + result.stderr
    # One file looked at, and nothing found: every refusal written there was needed.
    assert report["summary"]["filesAnalyzed"] == 1
    assert report["summary"]["errorCount"] == 0
