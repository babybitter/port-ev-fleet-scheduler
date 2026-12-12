"""Writing a data pack into the database, and reading it back to check."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Table, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection

from portev.persistence.base import Base
from portev.persistence.pack.fingerprint import pack_hash
from portev.persistence.pack.problem import PackConflict, PackInvalid
from portev.persistence.pack.reader import RESULT_SPECS, SPECS, DataPack, PackTable
from portev.persistence.pack.rules import validate_pack

SOURCE_KIND = "dataset"
# The reference results of a scenario belong to a run of their own, which the
# import makes for them.
REFERENCE_SUFFIX = "-BASELINE"
REFERENCE_POLICY = "fcfs_baseline"
# No code of this system produced the reference results, and the pack does not
# say what did.
REFERENCE_CODE = "data-pack"
# The KPI a result file holds are those of the whole shift.
SHIFT = "shift"

STATION_TABLE = Base.metadata.tables["charging_station"]
RUN_TABLE = Base.metadata.tables["sim_run"]


@dataclass(frozen=True)
class LoadResult:
    """What one import wrote."""

    pack_hash: str
    scenarios: int
    rows: int
    """Rows taken from the files of the pack: the master data and the reference results."""
    tables: int
    """Tables filled from a file."""
    stations: int
    """Charging stations derived from the chargers."""
    runs: int
    """Reference runs made for the reference results."""


@dataclass(frozen=True)
class Mismatch:
    """One difference between the database and the pack."""

    table: str
    key: str
    column: str | None
    """None when the row as a whole is missing or should not be there."""
    expected: Any
    actual: Any

    def __str__(self) -> str:
        where = f"{self.table} {self.key}".strip()
        if self.column is None:
            return f"{where}: the pack has {self.expected}, the database {self.actual}"
        return (
            f"{where}: {self.column} is {self.actual!r} in the database, "
            f"{self.expected!r} in the pack"
        )


@dataclass(frozen=True)
class VerifyResult:
    """What one comparison of the database with a pack found."""

    compared: int
    """Rows of the pack that were found in the database and compared field by field."""
    stations: int
    """Charging stations that were found in the database and compared."""
    runs: int
    """Reference runs that were found in the database and compared."""
    mismatches: list[Mismatch]


def station_rows(pack: DataPack) -> dict[tuple[str, str], dict[str, Any]]:
    """A charging station for every group of chargers of a scenario that share a node.

    The data set has no file for stations: its chargers stand at a few nodes, one
    to a node. A station is what limits the power the chargers at a node draw
    together, so each is sized as the sum of the power of its chargers. The
    stations of a scenario are numbered by node, N00 before N06 before N11.
    """
    nodes: dict[str, set[str]] = defaultdict(set)
    power: dict[tuple[str, str], float] = defaultdict(float)
    for row in pack.tables["charger"].rows:
        if row is not None:
            at = (row["scenario_id"], row["node_id"])
            nodes[row["scenario_id"]].add(row["node_id"])
            power[at] += row["power_kw"]
    stations: dict[tuple[str, str], dict[str, Any]] = {}
    for scenario_id, scenario_nodes in nodes.items():
        for index, node_id in enumerate(sorted(scenario_nodes), start=1):
            stations[scenario_id, node_id] = {
                "scenario_id": scenario_id,
                "station_id": f"{scenario_id}-ST{index:02d}",
                "node_id": node_id,
                "max_power_kw": power[scenario_id, node_id],
            }
    return stations


def reference_run_id(scenario_id: str) -> str:
    """The run the reference results of a scenario belong to."""
    return scenario_id + REFERENCE_SUFFIX


def reference_runs(pack: DataPack, digest: str) -> list[dict[str, Any]]:
    """One run per row of the summary file: the run the reference results belong to.

    It is finished at the end of the shift, was computed with no configuration
    version, and by no code this system knows: the pack says no more about it.
    The seed and the name of the policy are what the summary file gives. A pack
    without that file has no reference runs.
    """
    summary = pack.results.get("kpi_result")
    if summary is None:
        return []
    shifts = {
        row["scenario_id"]: row["shift_length_min"]
        for row in pack.tables["scenario"].rows
        if row is not None
    }
    return [
        {
            "run_id": reference_run_id(row["scenario_id"]),
            "scenario_id": row["scenario_id"],
            "parent_run_id": None,
            "policy_id": REFERENCE_POLICY,
            "algorithm_version": row["algorithm_version"],
            "config_version_id": None,
            "seed": row["seed"],
            "status": "finished",
            "sim_time_min": shifts[row["scenario_id"]],
            "revision": 0,
            "speed": 1.0,
            "running": False,
            "input_hash": digest,
            "code_fingerprint": REFERENCE_CODE,
            "last_event_seq": 0,
        }
        for row in _typed(summary)
    ]


def _typed(file: PackTable) -> list[dict[str, Any]]:
    """The typed rows of a file, in the order of the file."""
    return [row for row in file.rows if row is not None]


def _expected(pack: DataPack, name: str, digest: str) -> list[dict[str, Any]]:
    """What a master data table must hold: the rows of its file and what the import adds."""
    rows = [dict(row) for row in _typed(pack.tables[name])]
    if name == "scenario":
        for row in rows:
            row.update(source_kind=SOURCE_KIND, pack_hash=digest)
    elif name == "charger":
        stations = station_rows(pack)
        for row in rows:
            row["station_id"] = stations[row["scenario_id"], row["node_id"]]["station_id"]
    return rows


def _expected_results(pack: DataPack, name: str) -> list[dict[str, Any]]:
    """What a table of reference results must hold.

    The rows of its file, for the reference run of their scenario. The columns
    the file does not have stay empty.
    """
    table = RESULT_SPECS[name].table
    rows: list[dict[str, Any]] = []
    for row in _typed(pack.results[name]):
        written = {column.name: row[column.name] for column in table.columns if column.name in row}
        written["run_id"] = reference_run_id(row["scenario_id"])
        if name == "kpi_result":
            written["scope"] = SHIFT
        rows.append(written)
    return rows


def _write(connection: Connection, table: Table, rows: Iterable[dict[str, Any]]) -> None:
    rows = list(rows)
    if rows:
        connection.execute(insert(table), rows)


def _write_in_place(connection: Connection, table: Table, rows: list[dict[str, Any]]) -> None:
    """Write rows that other tables refer to: one that is there is brought up to date."""
    if not rows:
        return
    keys = [column.key for column in table.primary_key.columns]
    statement = insert(table).values(rows)
    changed = {
        column.key: getattr(statement.excluded, column.key)
        for column in table.columns
        if column.key not in keys
    }
    connection.execute(statement.on_conflict_do_update(index_elements=keys, set_=changed))


def load_pack(connection: Connection, pack: DataPack, *, replace: bool = False) -> LoadResult:
    """Write the pack into the database through `connection`.

    The caller owns the transaction, so that a pack that fails halfway leaves
    nothing behind. The import replaces exactly the scenarios the pack names and
    nothing else; whatever belonged to them goes with them. A scenario of the
    pack that is in the database but did not come from a pack is left alone
    unless `replace` is given.

    The rows of a scenario themselves stay where they are and are brought up to
    date, because runs and evaluation trials name them. The reference results of
    the pack go to a run made for each scenario; the reference run the scenarios
    had goes with what it held.
    """
    issues = validate_pack(pack)
    if issues:
        raise PackInvalid(issues)
    digest = pack_hash(pack)
    scenario = SPECS["scenario"].table
    ids = pack.scenario_ids
    kept = (
        connection.execute(
            select(scenario.c.scenario_id).where(
                scenario.c.scenario_id.in_(ids), scenario.c.source_kind != SOURCE_KIND
            )
        )
        .scalars()
        .all()
    )
    if kept and not replace:
        raise PackConflict(kept)

    for name, spec in reversed(SPECS.items()):
        if name == "network_node":
            # The chargers stood at the stations, and are gone by now: the stations
            # can go, before the nodes they stand at.
            connection.execute(delete(STATION_TABLE).where(STATION_TABLE.c.scenario_id.in_(ids)))
        if name != "scenario":
            connection.execute(delete(spec.table).where(spec.table.c.scenario_id.in_(ids)))
    reference = [reference_run_id(scenario_id) for scenario_id in ids]
    connection.execute(delete(RUN_TABLE).where(RUN_TABLE.c.run_id.in_(reference)))

    stations = list(station_rows(pack).values())
    for name, spec in SPECS.items():
        if name == "charger":
            _write(connection, STATION_TABLE, stations)
        rows = _expected(pack, name, digest)
        if name == "scenario":
            _write_in_place(connection, spec.table, rows)
        else:
            _write(connection, spec.table, rows)
    runs = reference_runs(pack, digest)
    _write(connection, RUN_TABLE, runs)
    for name, spec in RESULT_SPECS.items():
        if name in pack.results:
            _write(connection, spec.table, _expected_results(pack, name))
    return LoadResult(
        pack_hash=digest,
        scenarios=len(ids),
        rows=sum(len(_expected(pack, name, digest)) for name in SPECS)
        + sum(len(_expected_results(pack, name)) for name in pack.results),
        tables=len(pack.tables) + len(pack.results),
        stations=len(stations),
        runs=len(runs),
    )


def verify_pack(
    connection: Connection, pack: DataPack, *, sample: int | None = None
) -> VerifyResult:
    """Compare the database with the pack, field by field.

    The master data of the scenarios of the pack is compared with their files,
    and the reference results with theirs. Every row is compared unless `sample`
    is given; then that many rows, spread over the files in proportion to their
    size, are, and a row of the database that the sample does not name is not
    reported. What the import derives, the charging stations and the reference
    runs, is compared in full either way.
    """
    digest = pack_hash(pack)
    ids = pack.scenario_ids
    reference = [reference_run_id(scenario_id) for scenario_id in ids]
    taken = sampled(pack, sample) if sample is not None else None
    mismatches: list[Mismatch] = []
    compared = 0
    for name, spec in SPECS.items():
        if name not in pack.tables:
            mismatches.append(Mismatch(Path(spec.file).stem, "", None, "a file", "no file"))
            continue
        expected = _expected(pack, name, digest)
        if taken is not None:
            expected = [expected[index] for index in taken.get(name, [])]
        found, missing = _compare(
            connection,
            spec.table,
            expected,
            spec.table.c.scenario_id.in_(ids),
            complete=taken is None,
            called=Path(spec.file).stem,
        )
        compared += found
        mismatches += missing
    for name, spec in RESULT_SPECS.items():
        if name not in pack.results:
            continue
        expected = _expected_results(pack, name)
        if taken is not None:
            expected = [expected[index] for index in taken.get(name, [])]
        found, missing = _compare(
            connection,
            spec.table,
            expected,
            spec.table.c.run_id.in_(reference),
            complete=taken is None,
            called=Path(spec.file).stem,
        )
        compared += found
        mismatches += missing
    stations, missing = _compare(
        connection,
        STATION_TABLE,
        list(station_rows(pack).values()),
        STATION_TABLE.c.scenario_id.in_(ids),
        complete=True,
        called=STATION_TABLE.name,
    )
    runs, missing_runs = _compare(
        connection,
        RUN_TABLE,
        reference_runs(pack, digest),
        RUN_TABLE.c.run_id.in_(reference),
        complete=True,
        called=RUN_TABLE.name,
    )
    return VerifyResult(
        compared=compared,
        stations=stations,
        runs=runs,
        mismatches=mismatches + missing + missing_runs,
    )


def _compare(
    connection: Connection,
    table: Table,
    expected: list[dict[str, Any]],
    where: ColumnElement[bool],
    *,
    complete: bool,
    called: str,
) -> tuple[int, list[Mismatch]]:
    """Compare `expected` with the rows of the table that `where` selects.

    A difference names the table as `called`, which is the name of its file.
    Returns how many rows were found, and every difference. A row of the
    database that `expected` does not name is a difference only when `expected`
    is the whole table.
    """
    keys = [column.name for column in table.primary_key.columns]
    shown = [name for name in keys if name != "scenario_id"] or keys
    stored = {
        tuple(row[name] for name in keys): dict(row)
        for row in connection.execute(select(table).where(where)).mappings()
    }
    mismatches: list[Mismatch] = []
    found = 0
    for row in expected:
        key = "/".join(str(row[name]) for name in shown)
        actual = stored.pop(tuple(row[name] for name in keys), None)
        if actual is None:
            mismatches.append(Mismatch(called, key, None, "a row", "no row"))
            continue
        found += 1
        for column, value in row.items():
            if actual[column] != value:
                mismatches.append(Mismatch(called, key, column, value, actual[column]))
    if complete:
        for values in stored:
            mismatches.append(Mismatch(called, "/".join(values), None, "no row", "a row"))
    return found, mismatches


def sampled(pack: DataPack, size: int) -> dict[str, list[int]]:
    """Which rows to compare when only `size` of the pack are checked.

    The rows are spread over the files that fill a table in proportion to their
    size and, within a file, evenly over it. Every file that has rows takes at
    least one as long as the size allows; a smaller sample takes the first
    tables in the order they are written. The choice is the same every time, so
    a run can be repeated.
    """
    files = {**pack.tables, **pack.results}
    sizes = {name: sum(row is not None for row in file.rows) for name, file in files.items()}
    if size < 0:
        raise ValueError("the size of a sample is not negative")
    named = [name for name, count in sizes.items() if count]
    if size < len(named):
        chosen = set(named[:size])
        return {name: [0] if name in chosen else [] for name in sizes}
    total = sum(sizes.values())
    if total == 0:
        return {name: [] for name in sizes}
    # The share of a table is proportional to its size.
    share = {name: size * count / total for name, count in sizes.items()}
    take = {name: min(count, 1) for name, count in sizes.items()}
    left = min(size, total) - sum(take.values())
    while left > 0:
        # The table furthest below its share gets the next row.
        name = max((n for n in named if take[n] < sizes[n]), key=lambda n: share[n] - take[n])
        take[name] += 1
        left -= 1
    return {
        name: [index * sizes[name] // count for index in range(count)]
        for name, count in take.items()
    }
