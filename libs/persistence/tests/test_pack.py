"""A data pack as it is read, hashed, checked against its rules and sampled.

The scenario data set under docs/ is the pack these tests work on: it is read
from where it lies and never changed. A pack with something wrong in it is made
from it in memory, or written to a temporary directory when what is wrong is the
file itself.
"""

import ast
import json
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from portev.persistence.pack import (
    DataPack,
    PackError,
    pack_hash,
    read_pack,
    reader,
    rules,
    sampled,
    station_rows,
    validate_pack,
)
from portev.persistence.pack.reader import MANIFEST, SPECS, convert

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / "docs" / "数据集"
# The hash of the data set as it is. It changes when a file of the data set does.
DATASET_HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
MANIFEST_COUNTS = {"scenarios.csv": 1, "tasks.csv": 1}
SCENARIOS: str = (
    "scenario_id,seed,load_regime,shift_length_min,release_profile,generation_version\n"
    "S001,1,normal,480,none,1.0.0\n"
)
TASKS: str = (
    "scenario_id,task_id,release_min,deadline_min,priority,origin_node,destination_node,"
    "load_class,loaded_distance_km,loaded_travel_min,handling_min,loaded_kwh_per_km,"
    "handling_energy_kwh\n"
    "S001,T1,0,10,1,A,B,standard,1.0,2.0,3.0,4.0,5.0\n"
)
# The same task without its deadline: neither the column nor the value is in the file.
WITHOUT_DEADLINE = TASKS.replace("deadline_min,", "").replace("S001,T1,0,10,", "S001,T1,0,")

Where = Callable[[dict[str, str]], bool]
Problem = tuple[str, str, str]


@pytest.fixture(scope="module")
def dataset() -> DataPack:
    return read_pack(DATASET)


def problems(pack: DataPack) -> set[Problem]:
    """What is wrong with a pack, as (rule, table, key)."""
    return {(issue.rule, issue.table, issue.key) for issue in validate_pack(pack)}


def issues_in(pack: DataPack, table: str) -> list[tuple[str, str]]:
    """The structural problems of one file of a pack, as (rule, key)."""
    return [(issue.rule, issue.key) for issue in pack.issues if issue.table == table]


# --- making a pack with something wrong in it -----------------------------------------------


def first(row: dict[str, str]) -> bool:
    return True


def named(column: str, value: str) -> Where:
    return lambda row: row[column] == value


def changed(pack: DataPack, table: str, where: Where, **cells: str) -> DataPack:
    """A copy of the pack where the first row of `table` that `where` accepts has `cells`.

    The cells are given as the file spells them and are converted as the file's are.
    """
    other = deepcopy(pack)
    pack_table = other.tables[table]
    index = next(i for i, row in enumerate(pack_table.cells) if where(row))
    typed = pack_table.rows[index]
    assert typed is not None
    for column, text in cells.items():
        pack_table.cells[index][column] = text
        if column in SPECS[table].table.c:
            typed[column] = convert(text, SPECS[table].table.c[column])
    return other


def changed_all(pack: DataPack, table: str, where: Where, **cells: str) -> DataPack:
    """Like `changed`, for every row of `table` that `where` accepts."""
    other = deepcopy(pack)
    pack_table = other.tables[table]
    for index, row in enumerate(pack_table.cells):
        if where(row):
            typed = pack_table.rows[index]
            assert typed is not None
            for column, value in cells.items():
                row[column] = value
                if column in SPECS[table].table.c:
                    typed[column] = convert(value, SPECS[table].table.c[column])
    return other


def dropped(pack: DataPack, table: str, where: Where) -> DataPack:
    other = deepcopy(pack)
    pack_table = other.tables[table]
    index = next(i for i, row in enumerate(pack_table.cells) if where(row))
    del pack_table.cells[index]
    del pack_table.rows[index]
    return other


def appended(pack: DataPack, table: str, cells: dict[str, str]) -> DataPack:
    other = deepcopy(pack)
    pack_table = other.tables[table]
    spec = SPECS[table]
    pack_table.rows.append(
        {column.name: convert(cells[column.name], column) for column in spec.written}
    )
    pack_table.cells.append(dict(cells))
    return other


def with_manifest(pack: DataPack, **changes: Any) -> DataPack:
    other = deepcopy(pack)
    other.manifest.update(changes)
    return other


def write_pack(
    directory: Path, files: dict[str, str], manifest: dict[str, Any] | None = None
) -> Path:
    """Write a pack of CSV files given as text; the manifest counts their rows unless given."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8", newline="")
    if manifest is None:
        lines = {name: text.count("\n") - 1 for name, text in files.items()}
        manifest = {"row_counts_excluding_headers": lines}
    (directory / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return directory


# --- the data set as it is ------------------------------------------------------------------


def test_the_data_set_is_read_as_the_manifest_lists_it(dataset: DataPack) -> None:
    assert dataset.issues == []
    assert dataset.master_rows == 7410
    assert sum(len(table.cells) for table in dataset.files.values()) == 8640
    for name, expected in dataset.manifest["row_counts_excluding_headers"].items():
        assert len(dataset.files[name].cells) == expected, name
    assert len(dataset.tables) == 9
    assert list(dataset.other_files) == ["baseline_task_results.csv", "baseline_summary.csv"]


def test_the_data_set_breaks_none_of_its_rules(dataset: DataPack) -> None:
    assert validate_pack(dataset) == []
    assert dataset.scenario_ids == [f"S{i:03d}" for i in range(1, 31)]


def test_the_hash_of_the_data_set_is_the_one_recorded(dataset: DataPack) -> None:
    assert pack_hash(dataset) == DATASET_HASH


def test_rows_are_typed_as_their_columns_ask(dataset: DataPack) -> None:
    task = dataset.tables["task"]
    first_row = task.rows[0]
    assert first_row is not None
    assert first_row["priority"] == 1 and isinstance(first_row["priority"], int)
    assert first_row["release_min"] == 0.374
    assert list(first_row) == [column.name for column in SPECS["task"].written]
    # A cell that is not there at all is written as NULL, not as an empty text.
    case = next(row for row in dataset.tables["data_quality_case"].rows if row)
    assert case["fault_type"] == "missing_soc" and case["injected_value"] is None
    scenario = dataset.tables["scenario"]
    first_scenario = scenario.rows[0]
    assert first_scenario is not None
    assert list(first_scenario) == [column.name for column in SPECS["scenario"].written]
    assert scenario.cells[0]["vehicle_count"] == "10"  # kept with the file, not written


# --- the rules, one row or one scenario at a time --------------------------------------------


RULES: list[tuple[str, Callable[[DataPack], DataPack], Problem]] = [
    (
        "a task that appears twice",
        lambda p: appended(p, "task", dict(p.tables["task"].cells[0])),
        ("primary-key", "tasks", "S001-T003"),
    ),
    (
        "a row of a scenario that is not",
        lambda p: changed(p, "vehicle", named("vehicle_id", "S001-V01"), scenario_id="S000"),
        ("scenario-reference", "vehicles", "S001-V01"),
    ),
    (
        "a node that the scenario does not have",
        lambda p: changed(p, "task", named("task_id", "S001-T003"), origin_node="N99"),
        ("node-reference", "tasks", "S001-T003"),
    ),
    (
        "an edge that joins a node to itself",
        lambda p: changed(p, "network_edge", named("edge_id", "S001-E02"), to_node="N00"),
        ("edge-endpoints", "network_edges", "S001-E02"),
    ),
    (
        "two edges between the same nodes",
        lambda p: changed(p, "network_edge", named("edge_id", "S001-E02"), to_node="N01"),
        ("edge-unique", "network_edges", "S001-E02"),
    ),
    (
        "a node that no road leads to",
        lambda p: changed_all(
            p, "network_edge", named("scenario_id", "S001"), from_node="N00", to_node="N01"
        ),
        ("network-connected", "network_edges", "S001"),
    ),
    (
        "a pair of nodes without a row in the travel matrix",
        lambda p: changed(
            p,
            "travel_matrix",
            lambda row: (
                row["scenario_id"] == "S001"
                and row["from_node"] == "N00"
                and row["to_node"] == "N02"
            ),
            to_node="N01",
        ),
        ("matrix-complete", "travel_matrix", "S001"),
    ),
    (
        "a travel matrix that is not the shortest path",
        lambda p: changed(
            p,
            "travel_matrix",
            lambda row: (
                row["scenario_id"] == "S001"
                and row["from_node"] == "N00"
                and row["to_node"] == "N01"
            ),
            empty_distance_km="9.5",
        ),
        ("matrix-shortest-path", "travel_matrix", "S001"),
    ),
    (
        "a task whose distance is not the route",
        lambda p: changed(p, "task", named("task_id", "S001-T003"), loaded_distance_km="9.5"),
        ("task-route", "tasks", "S001-T003"),
    ),
    (
        "a task that is faster loaded than the road is empty",
        lambda p: changed(p, "task", named("task_id", "S001-T003"), loaded_travel_min="0.5"),
        ("task-route", "tasks", "S001-T003"),
    ),
    (
        "a task due before it is released",
        lambda p: changed(p, "task", named("task_id", "S001-T003"), deadline_min="0.1"),
        ("task-window", "tasks", "S001-T003"),
    ),
    (
        "a task due after the shift",
        lambda p: changed(p, "task", named("task_id", "S001-T003"), deadline_min="500"),
        ("task-window", "tasks", "S001-T003"),
    ),
    (
        "a charger available after the shift",
        lambda p: changed(p, "charger", named("charger_id", "S001-C01"), available_to_min="500"),
        ("charger-window", "chargers", "S001-C01"),
    ),
    (
        "a vehicle that starts below its reserve",
        lambda p: changed(p, "vehicle", named("vehicle_id", "S001-V01"), initial_soc_pct="10"),
        ("vehicle-soc", "vehicles", "S001-V01"),
    ),
    (
        "a disturbance that outlasts the shift",
        lambda p: changed(p, "disturbance_def", named("event_id", "S001-D01"), duration_min="400"),
        ("disturbance-window", "scenario_events", "S001-D01"),
    ),
    (
        "a charger outage that names a vehicle",
        lambda p: changed(
            p, "disturbance_def", named("event_id", "S001-D01"), target_id="S001-V01"
        ),
        ("disturbance-target", "scenario_events", "S001-D01"),
    ),
    (
        "a task surge that names a task",
        lambda p: changed(
            p, "disturbance_def", named("event_id", "S001-D02"), target_id="S001-T003"
        ),
        ("disturbance-target", "scenario_events", "S001-D02"),
    ),
    (
        "a quality case about an entity that is not",
        lambda p: changed(
            p, "data_quality_case", named("case_id", "S001-Q101"), entity_id="S001-V99"
        ),
        ("case-reference", "data_quality_cases", "S001-Q101"),
    ),
    (
        "a duplicated task that is another task",
        lambda p: changed(
            p,
            "data_quality_case",
            lambda row: row["fault_type"] == "duplicate_task",
            injected_value="S001-T003",
        ),
        ("case-reference", "data_quality_cases", "S001-Q401"),
    ),
    (
        "a scenario that states another number of vehicles",
        lambda p: changed(p, "scenario", first, vehicle_count="9"),
        ("object-count", "scenarios", "S001"),
    ),
    (
        "a scenario with a charger missing",
        lambda p: dropped(p, "charger", named("charger_id", "S001-C03")),
        ("object-count", "scenarios", "S001"),
    ),
    (
        "a manifest that asks for four chargers per scenario",
        lambda p: with_manifest(p, charger_count_per_scenario=4),
        ("objects-per-scenario", "scenarios", "S030"),
    ),
    (
        "a manifest that counts one scenario too many",
        lambda p: with_manifest(p, scenario_count=31),
        ("scenario-count", "scenarios", ""),
    ),
    (
        "a manifest that counts a regime wrong",
        lambda p: with_manifest(p, load_regime_counts={"normal": 11, "peak": 10, "stress": 9}),
        ("load-regime-count", "scenarios", ""),
    ),
    (
        "a manifest with another shift",
        lambda p: with_manifest(p, shift_length_min=500),
        ("shift-length", "scenarios", "S001"),
    ),
    (
        "a seed that does not follow the rule",
        lambda p: changed(p, "scenario", first, seed="1"),
        ("seed-rule", "scenarios", "S001"),
    ),
]


@pytest.mark.parametrize(
    ("make", "problem"),
    [(make, problem) for _, make, problem in RULES],
    ids=[name for name, _, _ in RULES],
)
def test_a_rule_names_the_row_that_breaks_it(
    dataset: DataPack, make: Callable[[DataPack], DataPack], problem: Problem
) -> None:
    assert problem in problems(make(dataset))


# The rules of the files, each of which a test below makes a pack break.
FILE_RULES = {"file-missing", "row-count", "header", "row-shape", "column-missing", "value"}


def rule_codes() -> set[str]:
    """Every rule the reader and the rules can report, read from where they report it."""
    codes: set[str] = set()
    for module in (reader, rules):
        assert module.__file__ is not None
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            reported = ast.unparse(node.func).rsplit(".", 1)[-1]
            # An issue is made by `Issue(rule, ...)` or by `_add(issues, rule, ...)`.
            position = 0 if reported == "Issue" else 1
            if reported in {"Issue", "_add", "_count"}:
                argument = node.args[position]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    codes.add(argument.value)
    return codes


def test_every_rule_has_a_case_that_breaks_it() -> None:
    # Like the constraints of the tables (docs/adr/0009): a rule nobody breaks
    # in a test is a rule nobody knows still works.
    assert rule_codes() == {problem[0] for _, _, problem in RULES} | FILE_RULES


def test_one_dropped_charger_is_reported_once_and_names_what_it_breaks(dataset: DataPack) -> None:
    pack = dropped(dataset, "charger", named("charger_id", "S001-C03"))
    found = problems(pack)
    # The tables that point at the charger follow it: no rule repeats the count.
    assert ("object-count", "scenarios", "S001") in found
    assert ("objects-per-scenario", "scenarios", "S001") in found
    assert all(rule not in {"node-reference", "matrix-complete"} for rule, _, _ in found)


def test_a_broken_node_reference_stops_the_rules_that_walk_the_network(dataset: DataPack) -> None:
    pack = changed(
        dataset,
        "network_edge",
        named("edge_id", "S001-E02"),
        to_node="N99",
    )
    found = problems(pack)
    assert ("node-reference", "network_edges", "S001-E02") in found
    assert not {rule for rule, table, _ in found if table == "travel_matrix"}


def test_an_unreachable_network_is_reported_before_the_matrix_is_checked(dataset: DataPack) -> None:
    # Every road of the scenario now joins N00 and N01.
    pack = changed_all(
        dataset, "network_edge", named("scenario_id", "S001"), from_node="N00", to_node="N01"
    )
    found = problems(pack)
    assert ("network-connected", "network_edges", "S001") in found
    assert ("matrix-shortest-path", "travel_matrix", "S001") not in found


# --- the files ------------------------------------------------------------------------------


def test_a_pack_is_read_from_a_byte_order_mark_and_windows_line_endings(tmp_path: Path) -> None:
    directory = tmp_path / "pack"
    directory.mkdir()
    (directory / "scenarios.csv").write_bytes(SCENARIOS.replace("\n", "\r\n").encode())
    (directory / "tasks.csv").write_bytes(b"\xef\xbb\xbf" + TASKS.encode())
    (directory / MANIFEST).write_text(json.dumps({"row_counts_excluding_headers": MANIFEST_COUNTS}))
    pack = read_pack(directory)
    assert issues_in(pack, "scenarios") == [] and issues_in(pack, "tasks") == []
    assert pack.tables["scenario"].rows[0] == {
        "scenario_id": "S001",
        "seed": 1,
        "load_regime": "normal",
        "shift_length_min": 480.0,
        "release_profile": "none",
        "generation_version": "1.0.0",
    }


def test_columns_are_taken_by_name_not_by_position(tmp_path: Path) -> None:
    by_name = write_pack(tmp_path, {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS})
    lines = TASKS.splitlines()
    header = lines[0].split(",")
    row = lines[1].split(",")
    order = sorted(range(len(header)), key=lambda i: header[i])
    turned = ",".join(header[i] for i in order) + "\n" + ",".join(row[i] for i in order) + "\n"
    by_position = write_pack(tmp_path / "turned", {"scenarios.csv": SCENARIOS, "tasks.csv": turned})
    assert read_pack(by_name).tables["task"].rows == read_pack(by_position).tables["task"].rows


def test_a_column_the_table_does_not_have_is_kept_and_not_written(tmp_path: Path) -> None:
    with_count = SCENARIOS.replace(
        "generation_version\n", "generation_version,vehicle_count\n"
    ).replace("1.0.0\n", "1.0.0,10\n")
    pack = read_pack(write_pack(tmp_path, {"scenarios.csv": with_count, "tasks.csv": TASKS}))
    assert pack.tables["scenario"].cells[0]["vehicle_count"] == "10"
    row = pack.tables["scenario"].rows[0]
    assert row is not None and "vehicle_count" not in row


def test_a_pack_without_a_file_a_table_needs_is_said_so(tmp_path: Path) -> None:
    files = {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS}
    pack = read_pack(write_pack(tmp_path, files))
    assert [issue.table for issue in pack.issues if issue.rule == "file-missing"] == [
        "nodes",
        "network_edges",
        "travel_matrix",
        "vehicles",
        "chargers",
        "scenario_events",
        "data_quality_cases",
    ]
    assert {issue.rule for issue in validate_pack(pack)} == {"file-missing"}


@pytest.mark.parametrize(
    ("files", "manifest", "rule"),
    [
        ({"scenarios.csv": SCENARIOS}, MANIFEST_COUNTS, "file-missing"),
        (
            {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS},
            {"scenarios.csv": 1, "tasks.csv": 2},
            "row-count",
        ),
        (
            {"scenarios.csv": SCENARIOS.replace("seed,", "scenario_id,")},
            MANIFEST_COUNTS,
            "header",
        ),
        (
            {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS.replace(",5.0\n", "\n")},
            MANIFEST_COUNTS,
            "row-shape",
        ),
        (
            {"scenarios.csv": SCENARIOS, "tasks.csv": WITHOUT_DEADLINE},
            MANIFEST_COUNTS,
            "column-missing",
        ),
    ],
    ids=["file-missing", "row-count", "header", "row-shape", "column-missing"],
)
def test_what_is_wrong_with_a_file_is_collected_not_raised(
    tmp_path: Path, files: dict[str, str], manifest: dict[str, Any], rule: str
) -> None:
    pack = read_pack(write_pack(tmp_path, files, {"row_counts_excluding_headers": manifest}))
    assert rule in {issue.rule for issue in pack.issues}
    assert all(issue.rule in {rule, "file-missing"} for issue in validate_pack(pack))


def test_a_missing_column_leaves_the_rules_that_compare_rows_waiting(tmp_path: Path) -> None:
    files = {"scenarios.csv": SCENARIOS, "tasks.csv": WITHOUT_DEADLINE}
    # Nothing else is reported: the rows are not looked at until the column is back.
    pack = read_pack(write_pack(tmp_path, files))
    assert issues_in(pack, "tasks") == [("column-missing", "")]
    assert {issue.rule for issue in validate_pack(pack)} == {"column-missing", "file-missing"}


@pytest.mark.parametrize(
    ("column", "text"),
    [
        ("priority", "high"),
        ("priority", "1_0"),
        ("priority", "1.0"),
        ("release_min", "nan"),
        ("release_min", "inf"),
    ],
)
def test_a_cell_that_does_not_fit_its_column_is_an_issue(
    tmp_path: Path, column: str, text: str
) -> None:
    lines = TASKS.splitlines()
    header: list[str] = lines[0].split(",")
    row: list[str] = lines[1].split(",")
    row[header.index(column)] = text
    files = {
        "scenarios.csv": SCENARIOS,
        "tasks.csv": ",".join(header) + "\n" + ",".join(row) + "\n",
    }
    pack = read_pack(write_pack(tmp_path, files))
    task = pack.tables["task"]
    assert issues_in(pack, "tasks") == [("value", "T1")]
    assert task.rows == [None]


def test_numbers_are_read_in_the_notation_of_the_files(tmp_path: Path) -> None:
    files = {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS.replace("T1,0,10", "T1,1e-1,10")}
    pack = read_pack(write_pack(tmp_path, files))
    task = pack.tables["task"].rows[0]
    assert task is not None and task["release_min"] == 0.1


@pytest.mark.parametrize(
    ("manifest", "reason"),
    [
        (None, "does not exist"),
        ({"scenario_count": 1}, "lists no files"),
        ({"row_counts_excluding_headers": {"scenarios.csv": -1}}, "non-negative"),
        ({"row_counts_excluding_headers": {"scenarios.csv": "1"}}, "non-negative"),
        ({"row_counts_excluding_headers": {}}, "lists no files"),
    ],
    ids=["no-manifest", "no-counts", "negative", "not-a-number", "empty"],
)
def test_a_directory_that_is_not_a_pack_is_refused(
    tmp_path: Path, manifest: dict[str, Any] | None, reason: str
) -> None:
    if manifest is not None:
        (tmp_path / MANIFEST).write_text(json.dumps(manifest))
        (tmp_path / "scenarios.csv").write_text(SCENARIOS)
    with pytest.raises(PackError, match=reason):
        read_pack(tmp_path)


# --- the hash -------------------------------------------------------------------------------


def test_the_hash_does_not_depend_on_how_the_files_are_spelled(tmp_path: Path) -> None:
    plain = write_pack(tmp_path / "plain", {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS})
    windows = tmp_path / "windows"
    windows.mkdir()
    for name, text in {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS}.items():
        (windows / name).write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode())
    (windows / MANIFEST).write_text(
        json.dumps({"row_counts_excluding_headers": MANIFEST_COUNTS}, indent=4)
    )
    lines = TASKS.splitlines()
    header, row = lines[0].split(","), lines[1].split(",")
    turned = write_pack(
        tmp_path / "turned",
        {
            "scenarios.csv": SCENARIOS,
            "tasks.csv": ",".join(header[::-1]) + "\n" + ",".join(row[::-1]) + "\n",
        },
    )
    assert len({pack_hash(read_pack(directory)) for directory in (plain, windows, turned)}) == 1


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (TASKS, TASKS.replace(",10,", ",11,")),
        (TASKS, TASKS + "S001,T0,0,5,1,A,B,standard,1.0,2.0,3.0,4.0,5.0\n"),
        (SCENARIOS, SCENARIOS.replace(",1,", ",2,")),
    ],
    ids=["a cell", "the order of the rows", "the scenarios"],
)
def test_the_hash_changes_with_every_value_and_with_the_order_of_the_rows(
    tmp_path: Path, before: str, after: str
) -> None:
    first = write_pack(tmp_path / "first", {"scenarios.csv": SCENARIOS, "tasks.csv": before})
    second = write_pack(tmp_path / "second", {"scenarios.csv": SCENARIOS, "tasks.csv": after})
    assert pack_hash(read_pack(first)) != pack_hash(read_pack(second))


def test_the_hash_covers_the_manifest_and_the_reference_results(tmp_path: Path) -> None:
    base = {"scenarios.csv": SCENARIOS, "tasks.csv": TASKS, "baseline_summary.csv": "x\n1\n"}
    counts = {**MANIFEST_COUNTS, "baseline_summary.csv": 1}
    original = write_pack(tmp_path / "original", base, {"row_counts_excluding_headers": counts})
    other_results = write_pack(
        tmp_path / "results",
        {**base, "baseline_summary.csv": "x\n2\n"},
        {"row_counts_excluding_headers": counts},
    )
    other_manifest = write_pack(
        tmp_path / "manifest",
        base,
        {"row_counts_excluding_headers": counts, "scenario_count": 1},
    )
    hashes = {
        pack_hash(read_pack(directory)) for directory in (original, other_results, other_manifest)
    }
    assert len(hashes) == 3


# --- stations and samples -------------------------------------------------------------------


def test_a_station_is_derived_for_every_node_that_has_a_charger(dataset: DataPack) -> None:
    stations = [
        row for (scenario_id, _), row in station_rows(dataset).items() if scenario_id == "S001"
    ]
    assert [(row["station_id"], row["node_id"], row["max_power_kw"]) for row in stations] == [
        ("S001-ST01", "N00", 60.0),
        ("S001-ST02", "N06", 60.0),
        ("S001-ST03", "N11", 60.0),
    ]
    assert len(station_rows(dataset)) == 90


def test_chargers_that_share_a_node_share_a_station_of_the_sum_of_their_power(
    dataset: DataPack,
) -> None:
    pack = appended(
        dataset,
        "charger",
        {**dataset.tables["charger"].cells[0], "charger_id": "S001-C09", "power_kw": "40.0"},
    )
    station = station_rows(pack)["S001", "N00"]
    assert station["max_power_kw"] == 100.0 and len(station_rows(pack)) == 90


@pytest.mark.parametrize(
    ("size", "per_table"),
    [
        (100, None),
        (9, [1] * 9),
        (3, [1, 1, 1, 0, 0, 0, 0, 0, 0]),
        (0, [0] * 9),
        (20000, [30, 360, 510, 4320, 1200, 300, 90, 120, 480]),
    ],
)
def test_a_sample_spreads_its_rows_over_the_tables(
    dataset: DataPack, size: int, per_table: list[int] | None
) -> None:
    taken = sampled(dataset, size)
    counts = [len(taken[name]) for name in dataset.tables]
    if per_table is None:
        assert sum(counts) == size and min(counts) >= 1 and counts[3] == max(counts)
    else:
        assert counts == per_table
    for name, indexes in taken.items():
        rows = len(dataset.tables[name].rows)
        assert len(set(indexes)) == len(indexes) and all(0 <= i < rows for i in indexes)
    assert sampled(deepcopy(dataset), size) == taken


def test_a_negative_sample_is_a_mistake(dataset: DataPack) -> None:
    with pytest.raises(ValueError, match="negative"):
        sampled(dataset, -1)
