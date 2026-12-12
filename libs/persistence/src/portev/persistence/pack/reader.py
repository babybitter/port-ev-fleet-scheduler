"""Reading a data pack.

A pack is a directory that holds a manifest and one CSV file per table. The
scenario data set under docs/ is one. A pack is read where it lies and is never
copied.

Two views of every file are kept. `cells` are the rows exactly as the file
spells them; the pack hash is taken over them. `rows` are the same rows
converted to the types of the table columns; that is what the import writes.
Whatever is wrong with the structure of a pack is collected as an issue instead
of raised, so that one run reports everything at once: a file the manifest
lists and the pack lacks, a column a table needs, a cell that is not the number
its column asks for.
"""

import csv
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Column, Double, Integer, Table

import portev.persistence.master_data  # noqa: F401  (registers the models on Base)
from portev.persistence.base import Base
from portev.persistence.pack.problem import Issue, PackError

MANIFEST = "manifest.json"
COUNTS = "row_counts_excluding_headers"
# Reference results of the pack. They belong to the pack, so they are part of its
# hash, but they are not master data and are not loaded by the import.
BASELINE_FILES = ("baseline_task_results.csv", "baseline_summary.csv")

# Table, file of the pack that fills it, and the columns the import fills itself.
_TABLES: list[tuple[str, str, frozenset[str]]] = [
    ("scenario", "scenarios.csv", frozenset({"source_kind", "pack_hash"})),
    ("network_node", "nodes.csv", frozenset()),
    ("network_edge", "network_edges.csv", frozenset()),
    ("travel_matrix", "travel_matrix.csv", frozenset()),
    ("task", "tasks.csv", frozenset()),
    ("vehicle", "vehicles.csv", frozenset()),
    ("charger", "chargers.csv", frozenset({"station_id"})),
    ("disturbance_def", "scenario_events.csv", frozenset()),
    ("data_quality_case", "data_quality_cases.csv", frozenset()),
]
_BY_NAME = {table.name: table for table in Base.metadata.sorted_tables}


@dataclass(frozen=True)
class TableSpec:
    """A master data table, the file of the pack that fills it, and how."""

    table: Table
    file: str
    derived: frozenset[str]

    @property
    def written(self) -> list[Column[Any]]:
        """The columns whose values come from the file, in the order of the table."""
        return [column for column in self.table.columns if column.name not in self.derived]

    @property
    def key_columns(self) -> list[Column[Any]]:
        return list(self.table.primary_key.columns)


# In the order the tables are written: each after the tables it refers to.
SPECS: dict[str, TableSpec] = {
    name: TableSpec(_BY_NAME[name], file, derived) for name, file, derived in _TABLES
}
SPEC_BY_FILE: dict[str, TableSpec] = {spec.file: spec for spec in SPECS.values()}
# The one master data table no file fills: the import derives a station from the
# chargers of a scenario that share a node.
DERIVED_TABLES = frozenset({"charging_station"})


@dataclass(frozen=True)
class PackTable:
    """One CSV file of the pack."""

    name: str
    """The table the file fills; the name of the file without extension otherwise."""
    file: str
    columns: list[str]
    cells: list[dict[str, str]]
    rows: list[dict[str, Any] | None]
    """Typed rows; empty for a file that fills no table. A row is None where a cell
    did not have the type its column asks for, which is reported as an issue."""

    @property
    def spec(self) -> TableSpec | None:
        return SPEC_BY_FILE.get(self.file)

    @property
    def stem(self) -> str:
        """The name of the file without extension: how messages and the manifest call it."""
        return Path(self.file).stem


@dataclass(frozen=True)
class DataPack:
    """A data pack as read: its manifest, its files and what is wrong with its structure."""

    directory: Path
    manifest: dict[str, Any]
    files: dict[str, PackTable]
    issues: list[Issue]

    @property
    def tables(self) -> dict[str, PackTable]:
        """The files that fill a master data table, by table name, in the order of writing."""
        return {
            spec.table.name: self.files[spec.file]
            for spec in SPECS.values()
            if spec.file in self.files
        }

    @property
    def master_rows(self) -> int:
        """Rows in the files that fill a master data table."""
        return sum(len(table.cells) for table in self.tables.values())

    @property
    def other_files(self) -> dict[str, PackTable]:
        """The files that fill no table: the reference results that come with the pack."""
        return {name: table for name, table in self.files.items() if table.spec is None}

    @property
    def scenario_ids(self) -> list[str]:
        table = self.files["scenarios.csv"]
        return [row["scenario_id"] for row in table.rows if row is not None]


_INTEGER = re.compile(r"-?\d+\Z")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][-+]?\d+)?\Z")
# What csv.DictReader gives a row that has cells beyond the header, or fewer than it.
_EXTRA: Any = object()
_MISSING: Any = object()


def convert(cell: str, column: Column[Any]) -> Any:
    """The value of a cell for its column; ValueError when the cell does not fit it."""
    if cell == "":
        if not column.nullable:
            raise ValueError("is empty")
        return None
    if isinstance(column.type, Integer):
        if not _INTEGER.fullmatch(cell):
            raise ValueError(f"{cell!r} is not an integer")
        return int(cell)
    if isinstance(column.type, Double):
        if not _NUMBER.fullmatch(cell):
            raise ValueError(f"{cell!r} is not a number")
        value = float(cell)
        if not math.isfinite(value):
            raise ValueError(f"{cell!r} is not a finite number")
        return value
    return cell


def key_of(cells: dict[str, str], spec: TableSpec) -> str:
    """What a row is called in messages: its primary key cells, joined by a slash.

    A scenario is called by its id alone, and the scenario is left out of the
    key of every other row, where it is clear from the message.
    """
    names = [column.name for column in spec.key_columns]
    if len(names) > 1:
        names = [name for name in names if name != "scenario_id"]
    return "/".join(cells.get(name, "?") for name in names)


def read_pack(directory: Path | str) -> DataPack:
    """Read the pack in `directory`. Raises PackError when it is not one."""
    root = Path(directory)
    path = root / MANIFEST
    if not path.is_file():
        raise PackError(f"{path} does not exist: a data pack is a directory with a {MANIFEST}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise PackError(f"{path} cannot be read: {error}") from error
    counts = manifest.get(COUNTS) if isinstance(manifest, dict) else None
    if not isinstance(counts, dict) or not counts:
        raise PackError(f"{path} lists no files under {COUNTS}")
    for name, expected in counts.items():
        if not isinstance(name, str) or not isinstance(expected, int) or expected < 0:
            raise PackError(f"{path}: {COUNTS} must give a non-negative row count per file")

    issues: list[Issue] = []
    files: dict[str, PackTable] = {}
    for name, expected in counts.items():
        path = root / name
        if not path.is_file():
            issues.append(Issue("file-missing", Path(name).stem, "", _absent(name)))
            continue
        try:
            header, cells, problem = _read_csv(path)
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            raise PackError(f"{path} cannot be read: {error}") from error
        if problem is not None:
            issues.append(problem)
            continue
        if len(cells) != expected:
            issues.append(
                Issue("row-count", Path(name).stem, "", _row_count(name, len(cells), expected))
            )
        spec = SPEC_BY_FILE.get(name)
        files[name] = PackTable(
            name=spec.table.name if spec else Path(name).stem,
            file=name,
            columns=header,
            cells=cells,
            rows=_type_rows(name, header, cells, spec, issues) if spec else [],
        )
    for spec in SPECS.values():
        if spec.file not in files:
            issues.append(Issue("file-missing", Path(spec.file).stem, "", _needed(spec.file)))
    return DataPack(root, manifest, files, issues)


def _needed(name: str) -> str:
    return f"{name} fills the table {SPEC_BY_FILE[name].table.name} and is not in the pack"


def _absent(name: str) -> str:
    return f"{name} is listed in the manifest and is not in the pack"


def _row_count(name: str, found: int, expected: int) -> str:
    return f"{name} has {found} rows; the manifest lists {expected}"


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]], Issue | None]:
    """The header and the rows of a CSV file, or the one problem that stops reading it."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, restkey=_EXTRA, restval=_MISSING)
        header = list(reader.fieldnames or [])
        if len(set(header)) != len(header):
            return header, [], Issue("header", path.stem, "", f"{path.name} has a repeated column")
        cells: list[dict[str, str]] = []
        for line, row in enumerate(reader, start=2):
            if _EXTRA in row or any(value is _MISSING for value in row.values()):
                message = f"{path.name} line {line}: not one cell per column"
                return header, [], Issue("row-shape", path.stem, "", message)
            cells.append(dict(row))
    return header, cells, None


def _type_rows(
    name: str, header: list[str], cells: list[dict[str, str]], spec: TableSpec, issues: list[Issue]
) -> list[dict[str, Any] | None]:
    """The rows as the table wants them; every cell that does not fit becomes an issue."""
    missing = [column.name for column in spec.written if column.name not in header]
    if missing:
        joined = ", ".join(missing)
        issues.append(
            Issue("column-missing", Path(name).stem, "", f"{name} has no column {joined}")
        )
        return []
    rows: list[dict[str, Any] | None] = []
    for cells_of_row in cells:
        row: dict[str, Any] = {}
        for column in spec.written:
            try:
                row[column.name] = convert(cells_of_row[column.name], column)
            except ValueError as error:
                key = key_of(cells_of_row, spec)
                issues.append(Issue("value", Path(name).stem, key, f"{column.name} {error}"))
                row = {}
                break
        rows.append(row or None)
    return rows
