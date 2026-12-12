"""The import of a data pack into the database, on a real PostgreSQL.

The data set under docs/ is imported into a database of this module's own, so
that the other tests, which start from empty tables, never see its rows.
"""

from collections.abc import Callable, Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    Double,
    Integer,
    Select,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import IntegrityError

from portev.persistence import migrate
from portev.persistence.__main__ import main as command_line
from portev.persistence.base import Base
from portev.persistence.evaluation import EvaluationJob, EvaluationTrial, KpiResult, KpiTaskResult
from portev.persistence.master_data import MASTER_DATA_TABLES
from portev.persistence.pack import (
    DataPack,
    LoadResult,
    PackConflict,
    PackInvalid,
    load_pack,
    read_pack,
    sampled,
    verify_pack,
)
from portev.persistence.pack.reader import RESULT_SPECS, SPECS
from portev.persistence.runtime import SimRun

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
DATASET_HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
MASTER_ROWS = 7410
PACK_ROWS = 8640
# What the import fills: the master data tables, the reference runs and the KPI of those runs.
FILLED = (*MASTER_DATA_TABLES, SimRun, KpiResult, KpiTaskResult)
WRITTEN = {
    "scenario": 30,
    "network_node": 360,
    "network_edge": 510,
    "travel_matrix": 4320,
    "task": 1200,
    "vehicle": 300,
    "charging_station": 90,
    "charger": 90,
    "tariff_period": 0,
    "disturbance_def": 120,
    "data_quality_case": 480,
    "sim_run": 30,
    "kpi_result": 30,
    "kpi_task_result": 1200,
}
# The run the reference results of a scenario belong to, and the one column of a
# result file that fills a column of another name.
REFERENCE_SUFFIX = "-BASELINE"
RENAMED = {"mean_tardiness_min_all_completed": "mean_tardiness_min"}


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """A database of this module's own, migrated: the import commits into it."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def imported(store: Engine) -> LoadResult:
    with store.begin() as connection:
        return load_pack(connection, read_pack(DATASET))


def rows_in(engine: Engine) -> dict[str, int]:
    """How many rows every table the import fills has."""
    with engine.connect() as connection:
        return {
            model.__tablename__: connection.execute(
                select(func.count()).select_from(model)
            ).scalar_one()
            for model in FILLED
        }


def where_of(table: Any, cells: dict[str, str]) -> Select[Any]:
    """A statement that finds the row of `table` a line of a file names."""
    names = [column.name for column in table.primary_key.columns]
    keys = {name: cells[name] for name in names}
    return select(table).where(*[table.c[name] == value for name, value in keys.items()])


def stored(column: Column[Any], text: str) -> Any:
    """What a cell of a file has to be in the table, decided here and not by the import."""
    if text == "":
        return None
    if isinstance(column.type, Integer):
        return int(text)
    if isinstance(column.type, Double):
        return float(text)
    if isinstance(column.type, Boolean):
        return text == "1"
    return text


def run_of(scenario_id: str) -> str:
    """The run the reference results of a scenario are written for."""
    return scenario_id + REFERENCE_SUFFIX


def found_row(connection: Connection, name: str, cells: dict[str, str]) -> Any:
    """The row the database holds for a line of the file that fills `name`."""
    if name == "kpi_result":
        return (
            connection.execute(
                where_of(
                    KpiResult.__table__, {"run_id": run_of(cells["scenario_id"]), "scope": "shift"}
                )
            )
            .mappings()
            .one()
        )
    if name == "kpi_task_result":
        return (
            connection.execute(
                where_of(KpiTaskResult.__table__, {"run_id": run_of(cells["scenario_id"]), **cells})
            )
            .mappings()
            .one()
        )
    return connection.execute(where_of(SPECS[name].table, cells)).mappings().one()


def compare_line(connection: Connection, name: str, cells: dict[str, str]) -> None:
    """Compare one line of a file with the row the database holds for it, field by field."""
    if name == "kpi_result":
        # The seed and the name of the policy are those of the run, not of its KPI.
        run = (
            connection.execute(select(SimRun).where(SimRun.run_id == run_of(cells["scenario_id"])))
            .mappings()
            .one()
        )
        assert run["seed"] == int(cells["seed"]), cells
        assert run["algorithm_version"] == cells["baseline_policy"], cells
    found = found_row(connection, name, cells)
    table = SPECS[name].table if name in SPECS else RESULT_SPECS[name].table
    for column, text in cells.items():
        field = RENAMED.get(column, column)
        if field in table.c:
            assert found[field] == stored(table.c[field], text), (name, cells)
    if name == "kpi_task_result":
        assert found["run_id"] == run_of(cells["scenario_id"]), cells


def pack_with(table: str, key: str, row: str, **cells: Any) -> DataPack:
    """A copy of the data set where the row called `row` of `table` has `cells`, typed already."""
    pack = deepcopy(read_pack(DATASET))
    lines = pack.tables.get(table) or pack.results[table]
    index = next(i for i, cells_of_row in enumerate(lines.cells) if cells_of_row[key] == row)
    typed = lines.rows[index]
    assert typed is not None
    typed.update(cells)
    return pack


def without_results(pack: DataPack) -> DataPack:
    """A copy of the pack without its two files of reference results."""
    other = deepcopy(pack)
    for spec in RESULT_SPECS.values():
        del other.files[spec.file]
        del other.manifest["row_counts_excluding_headers"][spec.file]
    return other


# --- what the import writes -----------------------------------------------------------------


def test_the_rows_written_are_the_ones_the_manifest_lists(imported: LoadResult) -> None:
    assert imported.rows == PACK_ROWS
    assert imported.scenarios == 30
    assert imported.tables == 11
    assert imported.stations == 90
    assert imported.runs == 30
    assert imported.pack_hash == DATASET_HASH


def test_every_table_has_the_rows_of_its_file(imported: LoadResult, store: Engine) -> None:
    assert rows_in(store) == WRITTEN


def test_every_row_of_the_pack_equals_the_csv_field_by_field(store: Engine) -> None:
    with store.connect() as connection:
        result = verify_pack(connection, read_pack(DATASET))
    assert result.compared == PACK_ROWS
    assert result.stations == 90
    assert result.runs == 30
    assert result.mismatches == []


def test_a_sample_of_100_rows_equals_the_csv_field_by_field(
    imported: LoadResult, store: Engine
) -> None:
    pack = read_pack(DATASET)
    compared = 0
    with store.connect() as connection:
        for name, indexes in sampled(pack, 100).items():
            lines = pack.tables.get(name) or pack.results[name]
            for index in indexes:
                compare_line(connection, name, lines.cells[index])
                compared += 1
    assert compared == 100


def test_the_scenario_says_where_it_came_from(store: Engine) -> None:
    scenario = SPECS["scenario"].table
    with store.connect() as connection:
        found = connection.execute(
            select(scenario.c.source_kind, scenario.c.pack_hash).distinct()
        ).all()
    assert found == [("dataset", DATASET_HASH)]


def test_every_charger_belongs_to_the_station_at_its_node(store: Engine) -> None:
    charger = SPECS["charger"].table
    station = Base.metadata.tables["charging_station"]
    with store.connect() as connection:
        wrong = connection.execute(
            select(func.count())
            .select_from(charger)
            .join(
                station,
                (station.c.scenario_id == charger.c.scenario_id)
                & (station.c.station_id == charger.c.station_id),
            )
            .where(station.c.node_id != charger.c.node_id)
        ).scalar_one()
        power = connection.execute(
            select(station.c.station_id, station.c.max_power_kw, func.sum(charger.c.power_kw))
            .join(
                charger,
                (charger.c.scenario_id == station.c.scenario_id)
                & (charger.c.station_id == station.c.station_id),
            )
            .group_by(station.c.station_id, station.c.max_power_kw)
            .having(station.c.max_power_kw != func.sum(charger.c.power_kw))
        ).all()
        stations = (
            connection.execute(
                select(station.c.station_id)
                .where(station.c.scenario_id == "S001")
                .order_by(station.c.station_id)
            )
            .scalars()
            .all()
        )
    assert wrong == 0
    assert power == []
    assert stations == ["S001-ST01", "S001-ST02", "S001-ST03"]


def test_importing_the_same_pack_again_changes_nothing(imported: LoadResult, store: Engine) -> None:
    before = rows_in(store)
    with store.begin() as connection:
        again = load_pack(connection, read_pack(DATASET))
        assert again == imported
    assert rows_in(store) == before
    with store.connect() as connection:
        assert verify_pack(connection, read_pack(DATASET)).mismatches == []


# --- the reference results ------------------------------------------------------------------


def test_the_reference_run_says_what_the_summary_file_says(store: Engine) -> None:
    with store.connect() as connection:
        run = connection.execute(select(SimRun).where(SimRun.run_id == "S001-BASELINE")).mappings()
        row = run.one()
        shift = connection.execute(
            select(SPECS["scenario"].table.c.shift_length_min).where(
                SPECS["scenario"].table.c.scenario_id == "S001"
            )
        ).scalar_one()
    assert row["scenario_id"] == "S001"
    assert row["policy_id"] == "fcfs_baseline"
    assert row["algorithm_version"] == (
        "FCFS_release_time_earliest_finish_feasible_vehicle_threshold_charge"
    )
    assert row["seed"] == 20261210
    # The reference results are of a whole shift, computed by no code this system knows.
    assert row["status"] == "finished" and row["running"] is False
    assert row["sim_time_min"] == shift == 480.0
    assert row["input_hash"] == DATASET_HASH
    assert row["config_version_id"] is None and row["parent_run_id"] is None
    assert row["code_fingerprint"]  # says that no code of this system produced them


def test_the_results_are_one_kpi_of_the_shift_and_one_row_per_task(store: Engine) -> None:
    with store.connect() as connection:
        scopes = connection.execute(select(KpiResult.scope).distinct()).scalars().all()
        runs = connection.execute(select(func.count()).select_from(SimRun)).scalar_one()
        tasks_per_run = (
            connection.execute(
                select(func.count()).select_from(KpiTaskResult).group_by(KpiTaskResult.run_id)
            )
            .scalars()
            .all()
        )
        # The measures the data set does not have are empty, not zero.
        priced = connection.execute(
            select(func.count()).select_from(KpiResult).where(KpiResult.energy_cost.is_not(None))
        ).scalar_one()
    assert scopes == ["shift"]
    assert runs == 30
    assert set(tasks_per_run) == {40}
    assert priced == 0


def test_importing_again_keeps_the_scenario_rows_that_runs_and_trials_name(
    imported: LoadResult, store: Engine
) -> None:
    # A run of a user and a trial of an evaluation name the scenario rows.
    try:
        with store.begin() as connection:
            connection.execute(
                insert(SimRun).values(
                    run_id="R-USER",
                    scenario_id="S001",
                    parent_run_id=None,
                    policy_id="rolling_heuristic",
                    algorithm_version="0.1.0",
                    config_version_id=None,
                    seed=1,
                    status="created",
                    sim_time_min=0.0,
                    revision=0,
                    speed=1.0,
                    running=False,
                    input_hash=DATASET_HASH,
                    code_fingerprint="working copy",
                )
            )
            connection.execute(
                insert(EvaluationJob).values(job_id="J1", suite="all", seeds=[1], status="queued")
            )
            connection.execute(
                insert(EvaluationTrial).values(
                    job_id="J1", scenario_id="S001", policy_id="rolling_heuristic", seed=1
                )
            )
        with store.begin() as connection:
            assert load_pack(connection, read_pack(DATASET)) == imported
        with store.connect() as connection:
            of_the_run = connection.execute(
                select(SimRun.scenario_id).where(SimRun.run_id == "R-USER")
            ).scalar_one()
            trials = connection.execute(
                select(func.count()).select_from(EvaluationTrial)
            ).scalar_one()
            assert verify_pack(connection, read_pack(DATASET)).mismatches == []
        assert of_the_run == "S001"
        assert trials == 1
    finally:
        # What the test added goes again, so that the counts of the other tests hold.
        with store.begin() as connection:
            connection.execute(delete(EvaluationJob).where(EvaluationJob.job_id == "J1"))
            connection.execute(delete(SimRun).where(SimRun.run_id == "R-USER"))


def test_a_pack_without_reference_results_has_no_reference_runs(
    imported: LoadResult, store: Engine
) -> None:
    # A pack replaces the scenarios it names wholly: what it does not hold goes.
    with store.begin() as connection:
        result = load_pack(connection, without_results(read_pack(DATASET)))
    assert result.rows == MASTER_ROWS
    assert result.tables == 9
    assert result.runs == 0
    assert {name for name, count in rows_in(store).items() if count} == {
        name for name, count in WRITTEN.items() if count
    } - {"sim_run", "kpi_result", "kpi_task_result"}

    with store.begin() as connection:  # the data set brings them back
        load_pack(connection, read_pack(DATASET))
    assert rows_in(store) == WRITTEN


# --- what the import refuses ----------------------------------------------------------------


def test_an_invalid_pack_writes_nothing(imported: LoadResult, store: Engine) -> None:
    pack = pack_with("vehicle", "vehicle_id", "S001-V01", initial_soc_pct=5.0)
    with pytest.raises(PackInvalid) as refused, store.begin() as connection:
        load_pack(connection, pack)
    assert [issue.rule for issue in refused.value.issues] == ["vehicle-soc"]
    assert rows_in(store) == WRITTEN


def test_results_that_disagree_with_the_pack_write_nothing(
    imported: LoadResult, store: Engine
) -> None:
    pack = pack_with("kpi_result", "scenario_id", "S001", on_time_tasks=1)
    with pytest.raises(PackInvalid) as refused, store.begin() as connection:
        load_pack(connection, pack)
    assert [issue.rule for issue in refused.value.issues] == ["result-consistent"]
    assert rows_in(store) == WRITTEN


def test_a_scenario_that_is_not_from_a_pack_is_left_alone(
    imported: LoadResult, store: Engine
) -> None:
    scenario = SPECS["scenario"].table
    with store.begin() as connection:
        connection.execute(
            update(scenario).where(scenario.c.scenario_id == "S001").values(source_kind="manual")
        )
    pack = read_pack(DATASET)
    with pytest.raises(PackConflict) as refused, store.begin() as connection:
        load_pack(connection, pack)
    assert refused.value.scenario_ids == ("S001",)
    with store.connect() as connection:
        kept = connection.execute(
            select(scenario.c.source_kind).where(scenario.c.scenario_id == "S001")
        ).scalar_one()
    assert kept == "manual"

    with store.begin() as connection:
        load_pack(connection, pack, replace=True)
    with store.connect() as connection:
        back = connection.execute(
            select(scenario.c.source_kind).where(scenario.c.scenario_id == "S001")
        ).scalar_one()
        assert verify_pack(connection, pack).mismatches == []
    assert back == "dataset"


def test_a_row_the_tables_refuse_leaves_nothing_behind(
    new_database: Callable[[], URL],
) -> None:
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    try:
        # The rules of the pack do not look at the capacity; a constraint of the table does.
        pack = pack_with("vehicle", "vehicle_id", "S030-V10", battery_capacity_kwh=0.0)
        with (
            pytest.raises(IntegrityError, match="ck_vehicle_capacity_positive"),
            engine.begin() as connection,
        ):
            load_pack(connection, pack)
        empty = set(rows_in(engine).values()) == {0}
    finally:
        engine.dispose()
    assert empty


# --- the commands ---------------------------------------------------------------------------


def run(monkeypatch: pytest.MonkeyPatch, url: URL, *arguments: str) -> int:
    """Run `python -m portev.persistence` with its arguments against `url`."""
    monkeypatch.setenv("PORTEV_DATABASE_URL", url.render_as_string(hide_password=False))
    return command_line(list(arguments))


def test_the_command_line_checks_imports_and_verifies(
    monkeypatch: pytest.MonkeyPatch, store: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, store.url, "import", "--check", str(DATASET)) == 0
    assert "no problems in 8,640 rows; nothing was written" in capsys.readouterr().out

    assert run(monkeypatch, store.url, "import", str(DATASET)) == 0
    out = capsys.readouterr().out
    assert (
        "8,640 rows written: 30 scenarios, 11 tables, 30 reference runs, "
        "90 charging stations derived"
    ) in out

    assert run(monkeypatch, store.url, "verify", "--sample", "100", str(DATASET)) == 0
    assert "100 of 8,640 rows compared" in capsys.readouterr().out
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 0
    out = capsys.readouterr().out
    assert "8,640 rows from the files, 30 reference runs and 90 charging stations" in out
    assert "all match" in out


def test_the_command_line_names_what_differs_and_the_import_mends_it(
    monkeypatch: pytest.MonkeyPatch, store: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    vehicle = SPECS["vehicle"].table
    with store.begin() as connection:
        connection.execute(
            update(vehicle).where(vehicle.c.vehicle_id == "S001-V01").values(empty_kwh_per_km=9.0)
        )
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 1
    out = capsys.readouterr().out
    assert "vehicles S001-V01: empty_kwh_per_km is 9.0 in the database, 2.1258 in the pack" in out
    assert run(monkeypatch, store.url, "import", str(DATASET)) == 0
    capsys.readouterr()
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 0
    assert "all match" in capsys.readouterr().out


def test_the_command_line_names_a_result_that_differs(
    monkeypatch: pytest.MonkeyPatch, store: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    with store.begin() as connection:
        connection.execute(
            update(KpiTaskResult)
            .where(KpiTaskResult.run_id == "S001-BASELINE", KpiTaskResult.task_id == "S001-T003")
            .values(tardiness_min=9.0)
        )
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 1
    out = capsys.readouterr().out
    assert (
        "baseline_task_results S001-BASELINE/S001-T003: tardiness_min is 9.0 in the database, "
        "0.0 in the pack"
    ) in out
    assert run(monkeypatch, store.url, "import", str(DATASET)) == 0
    capsys.readouterr()
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 0
    assert "all match" in capsys.readouterr().out


def test_the_command_line_refuses_what_it_cannot_write(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    nowhere = URL.create("postgresql+psycopg", username="portev", host="127.0.0.1", port=5999)
    assert run(monkeypatch, nowhere, "import", "--check", str(ROOT / "docs")) == 1
    assert "not a data pack" in capsys.readouterr().out

    assert run(monkeypatch, nowhere, "import", str(DATASET)) == 1
    assert "cannot reach the database" in capsys.readouterr().out


def test_the_command_line_waits_for_the_schema(
    monkeypatch: pytest.MonkeyPatch,
    new_database: Callable[[], URL],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run(monkeypatch, new_database(), "import", str(DATASET)) == 1
    assert "the database is at base; run `uv run python -m portev.persistence upgrade` first" in (
        capsys.readouterr().out
    )
