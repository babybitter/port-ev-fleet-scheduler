"""Writing a data pack into the master data tables, and reading it back to check."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Table, delete, insert, select
from sqlalchemy.engine import Connection

from portev.persistence.base import Base
from portev.persistence.pack.fingerprint import pack_hash
from portev.persistence.pack.problem import PackConflict, PackInvalid
from portev.persistence.pack.reader import SPECS, DataPack
from portev.persistence.pack.rules import validate_pack

SOURCE_KIND = "dataset"
STATION_TABLE = Base.metadata.tables["charging_station"]


@dataclass(frozen=True)
class LoadResult:
    """What one import wrote."""

    pack_hash: str
    scenarios: int
    rows: int
    """Rows taken from the files of the pack."""
    tables: int
    """Tables filled from a file."""
    stations: int
    """Charging stations derived from the chargers."""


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
        where = f"{self.table} {self.key}"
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


def _expected(pack: DataPack, name: str, digest: str) -> list[dict[str, Any]]:
    """What a table filled from a file must hold: the rows of the file and what the import adds."""
    rows = [dict(row) for row in pack.tables[name].rows if row is not None]
    if name == "scenario":
        for row in rows:
            row.update(source_kind=SOURCE_KIND, pack_hash=digest)
    elif name == "charger":
        stations = station_rows(pack)
        for row in rows:
            row["station_id"] = stations[row["scenario_id"], row["node_id"]]["station_id"]
    return rows


def _write(connection: Connection, table: Table, rows: Iterable[dict[str, Any]]) -> None:
    rows = list(rows)
    if rows:
        connection.execute(insert(table), rows)


def load_pack(connection: Connection, pack: DataPack, *, replace: bool = False) -> LoadResult:
    """Write the pack into the master data tables through `connection`.

    The caller owns the transaction, so that a pack that fails halfway leaves
    nothing behind. The import replaces exactly the scenarios the pack names and
    nothing else; whatever belonged to them goes with them. A scenario of the
    pack that is in the database but did not come from a pack is left alone
    unless `replace` is given.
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
    connection.execute(delete(scenario).where(scenario.c.scenario_id.in_(ids)))

    stations = list(station_rows(pack).values())
    for name, spec in SPECS.items():
        if name == "charger":
            _write(connection, STATION_TABLE, stations)
        _write(connection, spec.table, _expected(pack, name, digest))
    return LoadResult(
        pack_hash=digest,
        scenarios=len(ids),
        rows=sum(len(_expected(pack, name, digest)) for name in SPECS),
        tables=len(SPECS),
        stations=len(stations),
    )


def verify_pack(
    connection: Connection, pack: DataPack, *, sample: int | None = None
) -> VerifyResult:
    """Compare the master data of the scenarios of the pack with the pack, field by field.

    Every row is compared unless `sample` is given; then that many rows, spread
    over the tables in proportion to their size, are, and a row of the database
    that the sample does not name is not reported. The charging stations are
    derived, not in the pack, and are compared in full either way.
    """
    digest = pack_hash(pack)
    ids = pack.scenario_ids
    taken = sampled(pack, sample) if sample is not None else None
    mismatches: list[Mismatch] = []
    compared = 0
    for name, spec in SPECS.items():
        expected = _expected(pack, name, digest)
        if taken is not None:
            expected = [expected[index] for index in taken[name]]
        found, missing = _compare(
            connection,
            spec.table,
            expected,
            ids,
            complete=taken is None,
            called=Path(spec.file).stem,
        )
        compared += found
        mismatches += missing
    stations, missing = _compare(
        connection,
        STATION_TABLE,
        list(station_rows(pack).values()),
        ids,
        complete=True,
        called=STATION_TABLE.name,
    )
    return VerifyResult(compared=compared, stations=stations, mismatches=mismatches + missing)


def _compare(
    connection: Connection,
    table: Table,
    expected: list[dict[str, Any]],
    ids: list[str],
    *,
    complete: bool,
    called: str,
) -> tuple[int, list[Mismatch]]:
    """Compare `expected` with the rows the table holds for the scenarios `ids`.

    A difference names the table as `called`, which is the name of its file.
    Returns how many rows were found, and every difference. A row of the
    database that `expected` does not name is a difference only when `expected`
    is the whole table.
    """
    keys = [column.name for column in table.primary_key.columns]
    shown = [name for name in keys if name != "scenario_id"] or keys
    stored = {
        tuple(row[name] for name in keys): dict(row)
        for row in connection.execute(select(table).where(table.c.scenario_id.in_(ids))).mappings()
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

    The rows are spread over the tables in proportion to their size and, within
    a table, evenly over the file. Every table that has rows takes at least one
    as long as the size allows; a smaller sample takes the first tables in the
    order they are written. The choice is the same every time, so a run can be
    repeated.
    """
    sizes = {
        name: sum(row is not None for row in table.rows) for name, table in pack.tables.items()
    }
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
