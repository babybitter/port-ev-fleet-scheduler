"""Writing the KPI of a run into the two KPI tables.

`kpi_result` holds the KPI of a run for a scope, the whole shift unless said
otherwise; `kpi_task_result` holds how each of its tasks went. What is written
is what the two KPI contracts write: the summary and the task results are
checked against them before anything reaches the tables, and the task results
have to be the run's and to add up to what its summary counts.

The KPI of a run are one reading of it, and not a history of readings: writing
a run again replaces what it had.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, delete, insert
from sqlalchemy.exc import IntegrityError

from portev.contracts import KpiSummary, KpiTaskResult
from portev.persistence.base import Base
from portev.persistence.pack.loader import SHIFT

SUMMARY_TABLE = Base.metadata.tables["kpi_result"]
TASK_TABLE = Base.metadata.tables["kpi_task_result"]
DONE_IN_THE_SHIFT = "completed"


class KpiRefused(ValueError):
    """What was to be written as the KPI of a run is not what the KPI of a run can be."""


def write_kpi(
    connection: Connection,
    summary: Mapping[str, Any] | KpiSummary,
    task_results: Iterable[Mapping[str, Any] | KpiTaskResult],
    *,
    scope: str = SHIFT,
) -> int:
    """Write the KPI of one run through `connection`, and say how many task results were.

    The summary and the task results are as the KPI contracts write them. The
    run has to be in `sim_run` already: it is what the scenario, the policy and
    the seed of the KPI are read from. Everything is checked before anything is
    written, so that what is refused leaves the KPI of the run as they were.

    The caller owns the transaction.
    """
    try:
        checked = KpiSummary.model_validate(summary)
    except ValidationError as caught:
        raise KpiRefused(f"the summary is not what the KPI contract allows:\n{caught}") from caught
    rows: list[KpiTaskResult] = []
    for count, result in enumerate(task_results, 1):
        try:
            rows.append(KpiTaskResult.model_validate(result))
        except ValidationError as caught:
            raise KpiRefused(
                f"task result {count} is not what the KPI contract allows:\n{caught}"
            ) from caught
    _agrees(checked, rows)

    run_id = checked.run_id
    try:
        connection.execute(delete(SUMMARY_TABLE).where(SUMMARY_TABLE.c.run_id == run_id))
        connection.execute(delete(TASK_TABLE).where(TASK_TABLE.c.run_id == run_id))
        connection.execute(insert(SUMMARY_TABLE).values(_summary_row(checked, scope)))
        if rows:
            connection.execute(insert(TASK_TABLE), [_task_row(row, run_id) for row in rows])
    except IntegrityError as caught:
        raise KpiRefused(f"the tables refuse the KPI of run {run_id}: {caught.orig}") from caught
    return len(rows)


def _agrees(summary: KpiSummary, rows: Sequence[KpiTaskResult]) -> None:
    """The task results are the run's, and are what its summary counts."""
    foreign = [row.task_id for row in rows if row.scenario_id != summary.scenario_id]
    if foreign:
        raise KpiRefused(
            f"the results of tasks {', '.join(foreign)} are of another scenario"
            f" than {summary.scenario_id}"
        )
    done = [row for row in rows if row.status == DONE_IN_THE_SHIFT]
    counted = (len(rows), len(done), sum(1 for row in done if row.on_time))
    said = (summary.task_count, summary.completed_tasks, summary.on_time_tasks)
    if counted != said:
        raise KpiRefused(
            f"{counted} task results, of which {counted[1]} are done in the shift and"
            f" {counted[2]} on time, where the summary counts {said}:"
            " tasks, tasks done in the shift, tasks on time"
        )


def _summary_row(summary: KpiSummary, scope: str) -> dict[str, Any]:
    """What `kpi_result` holds: the run says the scenario, the policy and the seed."""
    row = summary.model_dump()
    latency = row.pop("replan_latency_ms")
    for name in ("scenario_id", "load_regime", "policy", "seed"):
        del row[name]
    times = {f"replan_latency_{name}_ms": value for name, value in latency.items()}
    return {**row, "scope": scope, **times}


def _task_row(result: KpiTaskResult, run_id: str) -> dict[str, Any]:
    """What `kpi_task_result` holds: the run says the scenario."""
    row = result.model_dump()
    del row["scenario_id"]
    return {"run_id": run_id, **row}
