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
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, Column, Double, Integer, Table

import portev.persistence.models  # noqa: F401  (registers the models on Base)
from portev.persistence.base import Base
from portev.persistence.pack.problem import Issue, PackError

MANIFEST = "manifest.json"
COUNTS = "row_counts_excluding_headers"

_BY_NAME: dict[str, Table] = {table.name: table for table in Base.metadata.sorted_tables}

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
class ResultSpec:
    """A file of reference results: the table its rows fill, and how.

    Every row becomes a row of `table`, for the reference run of its scenario.
    A column of the file fills the column of the table with the same name, or
    the one `renamed` names. The columns in `of_the_run` describe that run
    instead: they are typed as the column of the run they fill, and are written
    there. The columns in `given` are filled by the import, not by the file.
    """

    table: Table
    file: str
    renamed: Mapping[str, str]
    of_the_run: Mapping[str, Column[Any]]
    given: frozenset[str]
    key: tuple[str, ...]
    """The columns of the file that name a row in messages."""

    def column_of(self, name: str) -> Column[Any] | None:
        """The column that types a column of the file; None when the import only reads it."""
        column = self.table.columns.get(self.renamed.get(name, name))
        if column is None:
            column = self.of_the_run.get(name)
        return column

    def read(self, header: list[str]) -> list[tuple[str, Column[Any]]]:
        """The columns of `header` that are typed, each with the column that gives it a type."""
        return [(name, column) for name in header if (column := self.column_of(name)) is not None]

    @property
    def needed(self) -> list[str]:
        """The columns of the file a row cannot be written without.

        The scenario is among them: the reference run a row belongs to is the one of its scenario.
        """
        spelled = {to: from_ for from_, to in self.renamed.items()}
        names = ["scenario_id"]
        names += [
            spelled.get(column.name, column.name)
            for column in self.table.columns
            if not column.nullable and column.name not in self.given
        ]
        names += [
            name
            for name, column in self.of_the_run.items()
            if not column.nullable and column.name not in self.given
        ]
        return names


# Reference results of the pack, when it has them. They belong to the pack, so
# they are part of its hash, and the import writes them with the master data.
RESULT_SPECS: dict[str, ResultSpec] = {
    "kpi_result": ResultSpec(
        _BY_NAME["kpi_result"],
        "baseline_summary.csv",
        renamed={"mean_tardiness_min_all_completed": "mean_tardiness_min"},
        of_the_run={
            "seed": _BY_NAME["sim_run"].c.seed,
            "baseline_policy": _BY_NAME["sim_run"].c.algorithm_version,
        },
        given=frozenset({"run_id", "scope"}),
        key=("scenario_id",),
    ),
    "kpi_task_result": ResultSpec(
        _BY_NAME["kpi_task_result"],
        "baseline_task_results.csv",
        renamed={},
        of_the_run={},
        given=frozenset({"run_id"}),
        key=("task_id",),
    ),
}
RESULT_BY_FILE: dict[str, ResultSpec] = {spec.file: spec for spec in RESULT_SPECS.values()}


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
    def result(self) -> ResultSpec | None:
        return RESULT_BY_FILE.get(self.file)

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
    def results(self) -> dict[str, PackTable]:
        """The files that hold reference results, by table name."""
        return {
            spec.table.name: self.files[spec.file]
            for spec in RESULT_SPECS.values()
            if spec.file in self.files
        }

    @property
    def master_rows(self) -> int:
        """Rows in the files that fill a master data table."""
        return sum(len(table.cells) for table in self.tables.values())

    @property
    def result_rows(self) -> int:
        """Rows in the files that hold reference results."""
        return sum(len(table.cells) for table in self.results.values())

    @property
    def other_files(self) -> dict[str, PackTable]:
        """The files that fill no table."""
        return {
            name: table
            for name, table in self.files.items()
            if table.spec is None and table.result is None
        }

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
    if isinstance(column.type, Boolean):
        if cell not in ("0", "1"):
            raise ValueError(f"{cell!r} is not 0 or 1")
        return cell == "1"
    return cell


def key_of(cells: dict[str, str], name: str) -> str:
    """What a row is called in messages: its key cells, joined by a slash.

    A scenario is called by its id alone, and the scenario is left out of the
    key of every other row of the master data, where it is clear from the message.
    """
    spec = SPECS.get(name)
    if spec is not None:
        names = [column.name for column in spec.key_columns]
        if len(names) > 1:
            # The scenario is clear from the message; the key names the row inside it.
            names = [column for column in names if column != "scenario_id"]
    else:
        names = list(RESULT_SPECS[name].key)
    return "/".join(cells.get(column, "?") for column in names)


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
        filled = SPEC_BY_FILE.get(name) or RESULT_BY_FILE.get(name)
        files[name] = PackTable(
            name=filled.table.name if filled else Path(name).stem,
            file=name,
            columns=header,
            cells=cells,
            rows=_type_rows(filled, name, header, cells, issues) if filled else [],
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
    filled: TableSpec | ResultSpec,
    name: str,
    header: list[str],
    cells: list[dict[str, str]],
    issues: list[Issue],
) -> list[dict[str, Any] | None]:
    """The rows of a file as the import writes them; a cell that does not fit becomes an issue."""
    if isinstance(filled, TableSpec):
        typed = [(column.name, column) for column in filled.written]
        needed = [column.name for column in filled.written]
        # The columns the import only reads, to check the pack against itself.
        read: list[str] = []
    else:
        typed = filled.read(header)
        needed = filled.needed
        read = [column for column in header if filled.column_of(column) is None]
    missing = [column for column in needed if column not in header]
    if missing:
        joined = ", ".join(missing)
        issues.append(
            Issue("column-missing", Path(name).stem, "", f"{name} has no column {joined}")
        )
        return []
    rows: list[dict[str, Any] | None] = []
    for cells_of_row in cells:
        row: dict[str, Any] = {}
        for column, table_column in typed:
            try:
                row[table_column.name] = convert(cells_of_row[column], table_column)
            except ValueError as error:
                key = key_of(cells_of_row, filled.table.name)
                issues.append(Issue("value", Path(name).stem, key, f"{column} {error}"))
                row = {}
                break
        # A column the import only reads stays in the row as the file spells it.
        if row:
            row |= {column: cells_of_row[column] for column in read}
        rows.append(row or None)
    return rows
