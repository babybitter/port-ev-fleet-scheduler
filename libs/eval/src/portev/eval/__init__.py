"""The KPI of a run: what came of its tasks and its charges, and the measures figured from them.

A run is evaluated from everything it said. ``evaluate`` reads the tasks and
the charges off the events of a run that ended, and figures the KPI of the KPI
contract from them, as ``baseline_summary.csv`` figures its own::

    came = evaluate(scenario, events, run_id="RUN-1", policy="fcfs_baseline", seed=20261212)
    came.summary.to_json()
    [task.to_json() for task in came.tasks]

The two are what the two KPI tables hold, and the result contract checks them.
Nothing here reads or writes anything: it is all figured from what the run said.
"""

from portev.eval.results import (
    DONE,
    DONE_AFTER_SHIFT,
    KM_WRITTEN_AT,
    LEFT_ALONE,
    OVER,
    WRITTEN_AT,
    ChargeSession,
    TaskResult,
    WhatCameOfIt,
    keeps_its_reserve,
    read_off,
)
from portev.eval.summary import (
    AS_THE_DATA_SET_WRITES_IT,
    Evaluation,
    KpiSummary,
    QualityHandling,
    cost_of,
    evaluate,
    handled_as_expected,
    interpolated,
    nearest_rank,
    peak_power,
    summarise,
    the_tardiness_of,
)

__all__ = [
    "AS_THE_DATA_SET_WRITES_IT",
    "DONE",
    "DONE_AFTER_SHIFT",
    "KM_WRITTEN_AT",
    "LEFT_ALONE",
    "OVER",
    "WRITTEN_AT",
    "ChargeSession",
    "Evaluation",
    "KpiSummary",
    "QualityHandling",
    "TaskResult",
    "WhatCameOfIt",
    "cost_of",
    "evaluate",
    "handled_as_expected",
    "interpolated",
    "keeps_its_reserve",
    "nearest_rank",
    "peak_power",
    "read_off",
    "summarise",
    "the_tardiness_of",
]
