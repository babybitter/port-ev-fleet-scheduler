"""The import of a data pack into the master data tables, on a real PostgreSQL.

The data set under docs/ is imported into a database of this module's own, so
that the other tests, which start from empty tables, never see its rows.
"""

from collections.abc import Callable, Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Column, Double, Integer, Select, create_engine, func, select, update
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import IntegrityError

from portev.persistence import migrate
from portev.persistence.__main__ import main as command_line
from portev.persistence.base import Base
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
from portev.persistence.pack.reader import SPECS

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
DATASET_HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
MASTER_ROWS = 7410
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
}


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
    """How many rows every master data table has."""
    with engine.connect() as connection:
        return {
            model.__tablename__: connection.execute(
                select(func.count()).select_from(model)
            ).scalar_one()
            for model in MASTER_DATA_TABLES
        }


def where_of(model: Any, cells: dict[str, str]) -> Select[Any]:
    """A statement that finds the row of `model` a line of a file names."""
    names = [column.name for column in model.primary_key.columns]
    keys = {name: cells[name] for name in names}
    return select(model).where(*[model.c[name] == value for name, value in keys.items()])


def stored(column: Column[Any], text: str) -> Any:
    """What a cell of a file has to be in the table, decided here and not by the import."""
    if text == "":
        return None
    if isinstance(column.type, Integer):
        return int(text)
    if isinstance(column.type, Double):
        return float(text)
    return text


def pack_with(table: str, key: str, row: str, **cells: Any) -> DataPack:
    """A copy of the data set where the row called `row` of `table` has `cells`, typed already."""
    pack = deepcopy(read_pack(DATASET))
    lines = pack.tables[table]
    index = next(i for i, cells_of_row in enumerate(lines.cells) if cells_of_row[key] == row)
    typed = lines.rows[index]
    assert typed is not None
    typed.update(cells)
    return pack


# --- what the import writes -----------------------------------------------------------------


def test_the_rows_written_are_the_ones_the_manifest_lists(imported: LoadResult) -> None:
    assert imported.rows == MASTER_ROWS
    assert imported.scenarios == 30
    assert imported.tables == 9
    assert imported.stations == 90
    assert imported.pack_hash == DATASET_HASH


def test_every_table_has_the_rows_of_its_file(imported: LoadResult, store: Engine) -> None:
    assert rows_in(store) == WRITTEN


def test_every_row_of_the_pack_equals_the_csv_field_by_field(store: Engine) -> None:
    with store.connect() as connection:
        result = verify_pack(connection, read_pack(DATASET))
    assert result.compared == MASTER_ROWS
    assert result.stations == 90
    assert result.mismatches == []


def test_a_sample_of_100_rows_equals_the_csv_field_by_field(
    imported: LoadResult, store: Engine
) -> None:
    pack = read_pack(DATASET)
    compared = 0
    with store.connect() as connection:
        for name, indexes in sampled(pack, 100).items():
            model, lines = SPECS[name].table, pack.tables[name]
            for index in indexes:
                cells = lines.cells[index]
                found = connection.execute(where_of(model, cells)).mappings().one()
                for column, text in cells.items():
                    if column in model.c:
                        assert found[column] == stored(model.c[column], text), (name, cells)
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


# --- what the import refuses ----------------------------------------------------------------


def test_an_invalid_pack_writes_nothing(imported: LoadResult, store: Engine) -> None:
    pack = pack_with("vehicle", "vehicle_id", "S001-V01", initial_soc_pct=5.0)
    with pytest.raises(PackInvalid) as refused, store.begin() as connection:
        load_pack(connection, pack)
    assert [issue.rule for issue in refused.value.issues] == ["vehicle-soc"]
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
    assert "7,410 rows written: 30 scenarios, 9 tables, 90 charging stations derived" in out
    assert "baseline_task_results.csv with 1,200 rows" in out

    assert run(monkeypatch, store.url, "verify", "--sample", "100", str(DATASET)) == 0
    assert "100 of 7,410 rows compared" in capsys.readouterr().out
    assert run(monkeypatch, store.url, "verify", str(DATASET)) == 0
    assert "7,410 rows from the files and 90 charging stations" in capsys.readouterr().out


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
