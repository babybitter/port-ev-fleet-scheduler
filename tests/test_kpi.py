"""The KPI of a run written into the two KPI tables, on a real PostgreSQL.

The data set under docs/ is imported once into a database of this module's
own: its reference results are then in the two KPI tables, for the reference
run of each scenario. The fixed baseline is run on every scenario by this
system's own code, and what is evaluated from each run is written for a run of
its own. What the two tables then hold has to be what they hold for the
reference run, on every column the data set has.
"""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, func, insert, select
from sqlalchemy.engine import URL, Connection, Engine

from portev.dispatch import FcfsBaseline
from portev.eval import AS_THE_DATA_SET_WRITES_IT, Evaluation, evaluate
from portev.persistence import migrate
from portev.persistence.evaluation import KpiResult, KpiTaskResult
from portev.persistence.kpi import KpiRefused, write_kpi
from portev.persistence.pack import LoadResult, load_pack, read_pack
from portev.persistence.pack.loader import reference_run_id
from portev.persistence.runtime import SimRun
from tests.support.fleet_run import load, the_scenarios
from tests.support.scenarios import read_tables

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
DATASET_HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
OWN = "-OWN"
"""What the run of this system's own baseline on a scenario is called, after the scenario."""
DECIMALS: dict[str, int] = {
    name: decimals for name, (_, decimals) in AS_THE_DATA_SET_WRITES_IT.items()
}
"""The decimals ``baseline_summary.csv`` writes each measure it has to, by the name the table
and the contract give it."""
ADDED = (
    "unassigned_tasks",
    "energy_cost",
    "peak_charge_power_kw",
    "vehicle_utilization_pct",
    "replan_latency_p50_ms",
    "replan_latency_p95_ms",
    "replan_latency_max_ms",
    "quality_handling_rate_pct",
)
"""The columns the data set has no value for."""
TASK_COLUMNS = tuple(
    column.name for column in KpiTaskResult.__table__.columns if column.name != "run_id"
)


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """A database of this module's own, migrated: the import and the writes commit into it."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def imported(store: Engine) -> LoadResult:
    with store.begin() as connection:
        return load_pack(connection, read_pack(DATASET))


@pytest.fixture(scope="module")
def evaluated(imported: LoadResult) -> dict[str, Evaluation]:
    """Every scenario of the data set run under this system's baseline, and evaluated."""
    runs = {}
    for scenario in the_scenarios(read_tables()):
        engine = load(scenario, FcfsBaseline(), seed=scenario.seed)
        events = []
        while True:
            step = engine.step_to()
            events.extend(step.events)
            if step.finished:
                break
        runs[scenario.scenario_id] = evaluate(
            scenario,
            events,
            run_id=own_run(scenario.scenario_id),
            policy="fcfs_baseline",
            seed=scenario.seed,
        )
    return runs


def own_run(scenario_id: str) -> str:
    return scenario_id + OWN


@pytest.fixture(scope="module")
def written_runs(store: Engine, evaluated: dict[str, Evaluation]) -> None:
    """The KPI of this system's baseline written for a run of each scenario."""
    with store.begin() as connection:
        for scenario_id, came in evaluated.items():
            connection.execute(insert(SimRun), a_run(scenario_id))
            assert write_kpi(connection, *written(came)) == 40


def a_run(scenario_id: str, run_id: str | None = None) -> dict[str, Any]:
    """A finished run of the baseline on `scenario_id`, as ``sim_run`` holds it."""
    return {
        "run_id": run_id or own_run(scenario_id),
        "scenario_id": scenario_id,
        "parent_run_id": None,
        "policy_id": "fcfs_baseline",
        "algorithm_version": "1.0.0",
        "config_version_id": None,
        "seed": 20261210,
        "status": "finished",
        "sim_time_min": 480.0,
        "revision": 0,
        "speed": 1.0,
        "running": False,
        "input_hash": DATASET_HASH,
        "code_fingerprint": "test",
        "last_event_seq": 0,
    }


def written(came: Evaluation) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """What the KPI of a run are written from, as the two contracts write them."""
    return came.summary.to_json(), [task.to_json() for task in came.tasks]


def summary_of(connection: Connection, run_id: str) -> dict[str, Any]:
    found = connection.execute(
        select(KpiResult.__table__).where(KpiResult.run_id == run_id)
    ).mappings()
    return dict(found.one())


def tasks_of(connection: Connection, run_id: str) -> dict[str, dict[str, Any]]:
    """The task results of a run, by task."""
    found = connection.execute(
        select(KpiTaskResult.__table__).where(KpiTaskResult.run_id == run_id)
    ).mappings()
    return {row["task_id"]: dict(row) for row in found}


def rows_of(connection: Connection, run_id: str) -> tuple[int, int]:
    """How many rows the two KPI tables hold for a run."""
    return (
        connection.execute(
            select(func.count()).select_from(KpiResult).where(KpiResult.run_id == run_id)
        ).scalar_one(),
        connection.execute(
            select(func.count()).select_from(KpiTaskResult).where(KpiTaskResult.run_id == run_id)
        ).scalar_one(),
    )


# --- what the tables hold of this system's baseline --------------------------------------------


def test_the_kpi_written_for_the_baseline_are_what_the_tables_hold_for_the_reference(
    written_runs: None, store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    with store.connect() as connection:
        for scenario_id in evaluated:
            mine = summary_of(connection, own_run(scenario_id))
            reference = summary_of(connection, reference_run_id(scenario_id))
            # Every measure the data set has, to the decimals its file is written to.
            for column, decimals in DECIMALS.items():
                assert round(mine[column], decimals) == reference[column], (
                    scenario_id,
                    column,
                    mine[column],
                    reference[column],
                )
            # What the data set has no value for is filled here, and left empty for the reference.
            assert mine["unassigned_tasks"] == 0
            assert mine["energy_cost"] == 0.0
            assert mine["peak_charge_power_kw"] > 0.0
            assert mine["vehicle_utilization_pct"] > 0.0
            assert mine["replan_latency_p50_ms"] is None
            assert mine["replan_latency_p95_ms"] is None
            assert mine["replan_latency_max_ms"] is None
            assert mine["quality_handling_rate_pct"] == 100.0
            assert all(reference[column] is None for column in ADDED)

            mine_tasks = tasks_of(connection, own_run(scenario_id))
            reference_tasks = tasks_of(connection, reference_run_id(scenario_id))
            assert len(mine_tasks) == len(reference_tasks) == 40
            for task_id, row in mine_tasks.items():
                kept = reference_tasks[task_id]
                for column in TASK_COLUMNS:
                    assert row[column] == kept[column], (scenario_id, task_id, column)


def test_over_the_whole_data_set_it_is_what_the_summary_file_says(
    written_runs: None, store: Engine
) -> None:
    with store.connect() as connection:
        runs = select(KpiResult.run_id).where(KpiResult.run_id.like(f"%{OWN}"))
        on_time = connection.execute(
            select(func.sum(KpiResult.on_time_tasks)).where(KpiResult.run_id.in_(runs))
        ).scalar_one()
        charges = connection.execute(
            select(func.sum(KpiResult.charging_sessions)).where(KpiResult.run_id.in_(runs))
        ).scalar_one()
        tasks = connection.execute(
            select(func.count())
            .select_from(KpiTaskResult)
            .where(KpiTaskResult.run_id.like(f"%{OWN}"))
        ).scalar_one()

    # 80.00% of the 1,200 tasks on time, over 214 charges.
    assert (on_time, charges, tasks) == (960, 214, 1200)


def test_a_run_written_again_is_left_with_the_kpi_it_was_written_last_with(
    store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, tasks = written(evaluated["S017"])
    later = {**summary, "quality_handling_rate_pct": 75.0}
    with store.begin() as connection:
        write_kpi(connection, summary, tasks)
        write_kpi(connection, later, tasks)

    with store.connect() as connection:
        assert rows_of(connection, own_run("S017")) == (1, 40)
        assert summary_of(connection, own_run("S017"))["quality_handling_rate_pct"] == 75.0


def test_a_run_with_no_task_has_its_summary_and_no_task_results(
    store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, _ = written(evaluated["S001"])
    nothing = {
        **summary,
        "run_id": "S001-NOTHING",
        "task_count": 0,
        "completed_tasks": 0,
        "completion_rate_pct": 0.0,
        "on_time_tasks": 0,
        "on_time_completion_rate_pct": 0.0,
        "energy_per_completed_task_kwh": 0.0,
    }
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S001", "S001-NOTHING"))
        assert write_kpi(connection, nothing, []) == 0

    with store.connect() as connection:
        assert rows_of(connection, "S001-NOTHING") == (1, 0)
        assert summary_of(connection, "S001-NOTHING")["task_count"] == 0


# --- what is refused ----------------------------------------------------------------------------


BROKEN_SUMMARIES: dict[str, Any] = {
    "policy": {"policy": "nobody"},
    "completion_rate_pct": {"completion_rate_pct": 101.0},
    "vehicle_utilization_pct": {"vehicle_utilization_pct": 100.5},
    "p95": {"replan_latency_ms": {"p50": 1.0, "p95": -1.0, "max": 2.0}},
    "note": {"note": "by hand"},
}
BROKEN_TASKS: dict[str, Any] = {
    "status": {"status": "done"},
    "soc_after_pct": {"soc_after_pct": 120.0},
    "energy_kwh": {"energy_kwh": -1.0},
    "note": {"note": "by hand"},
}


@pytest.mark.parametrize("broken", sorted(BROKEN_SUMMARIES))
def test_a_summary_the_contract_refuses_is_written_not(
    store: Engine, evaluated: dict[str, Evaluation], broken: str
) -> None:
    summary, tasks = written(evaluated["S001"])
    run_id = f"S001-REFUSED-{broken}"
    what = {**summary, "run_id": run_id, **BROKEN_SUMMARIES[broken]}
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S001", run_id))
        with pytest.raises(KpiRefused) as caught:
            write_kpi(connection, what, tasks)

    assert str(caught.value).startswith("the summary is not what the KPI contract allows")
    with store.connect() as connection:
        assert rows_of(connection, run_id) == (0, 0)


def test_a_summary_without_a_measure_the_contract_needs_is_written_not(
    store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, tasks = written(evaluated["S001"])
    run_id = "S001-REFUSED-NO-SEED"
    what = {name: value for name, value in summary.items() if name != "seed"}
    what["run_id"] = run_id
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S001", run_id))
        with pytest.raises(KpiRefused) as caught:
            write_kpi(connection, what, tasks)

    assert "seed" in str(caught.value)
    with store.connect() as connection:
        assert rows_of(connection, run_id) == (0, 0)


@pytest.mark.parametrize("broken", sorted(BROKEN_TASKS))
def test_a_task_result_the_contract_refuses_is_written_not(
    store: Engine, evaluated: dict[str, Evaluation], broken: str
) -> None:
    summary, tasks = written(evaluated["S001"])
    run_id = f"S001-REFUSED-TASK-{broken}"
    what = {**summary, "run_id": run_id}
    rows = [{**tasks[1], **BROKEN_TASKS[broken]}, *tasks[2:], *tasks[:1]]
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S001", run_id))
        with pytest.raises(KpiRefused) as caught:
            write_kpi(connection, what, rows)

    # The second result is the broken one, and is said so.
    assert str(caught.value).startswith("task result 1 is not what the KPI contract allows")
    with store.connect() as connection:
        assert rows_of(connection, run_id) == (0, 0)


def test_task_results_of_another_scenario_are_not_written_as_the_run_s(
    store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, _ = written(evaluated["S005"])
    _, tasks = written(evaluated["S002"])
    run_id = "S005-FOREIGN"
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S005", run_id))
        with pytest.raises(KpiRefused) as caught:
            write_kpi(connection, {**summary, "run_id": run_id}, tasks)

    # Every result is of another scenario, and each is named.
    message = str(caught.value)
    assert message.startswith(f"the results of tasks {tasks[0]['task_id']}, ")
    assert message.endswith("are of another scenario than S005")
    assert all(row["task_id"] in message for row in tasks)
    with store.connect() as connection:
        assert rows_of(connection, run_id) == (0, 0)


@pytest.mark.parametrize(
    "short_by",
    [
        pytest.param("a row", id="a-row"),
        pytest.param("on_time_tasks", id="a-count"),
    ],
)
def test_task_results_that_do_not_add_up_to_their_summary_are_written_not(
    store: Engine, evaluated: dict[str, Evaluation], short_by: str
) -> None:
    summary, tasks = written(evaluated["S021"])
    if short_by == "a row":
        rows, what = tasks[1:], summary
    else:
        rows = tasks
        what = {**summary, "on_time_tasks": summary["on_time_tasks"] + 1}
    said = (what["task_count"], what["completed_tasks"], what["on_time_tasks"])
    run_id = f"S021-COUNT-{short_by.replace(' ', '-')}"
    with store.begin() as connection:
        connection.execute(insert(SimRun), a_run("S021", run_id))
        with pytest.raises(KpiRefused) as caught:
            write_kpi(connection, {**what, "run_id": run_id}, rows)

    assert f"where the summary counts {said}:" in str(caught.value)
    with store.connect() as connection:
        assert rows_of(connection, run_id) == (0, 0)


def test_a_run_that_is_not_there_cannot_have_kpi(
    store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, tasks = written(evaluated["S001"])
    what = {**summary, "run_id": "S001-NOWHERE"}
    with store.begin() as connection, pytest.raises(KpiRefused) as caught:
        write_kpi(connection, what, tasks)

    assert str(caught.value).startswith("the tables refuse the KPI of run S001-NOWHERE")
    with store.connect() as connection:
        assert rows_of(connection, "S001-NOWHERE") == (0, 0)


def test_what_is_refused_leaves_the_kpi_a_run_had(
    written_runs: None, store: Engine, evaluated: dict[str, Evaluation]
) -> None:
    summary, tasks = written(evaluated["S001"])
    with store.connect() as connection:
        assert rows_of(connection, own_run("S001")) == (1, 40)

    with store.begin() as connection, pytest.raises(KpiRefused):
        write_kpi(connection, summary, tasks[1:])

    # It was refused before anything was deleted.
    with store.connect() as connection:
        assert rows_of(connection, own_run("S001")) == (1, 40)
        assert len(tasks_of(connection, own_run("S001"))) == 40
