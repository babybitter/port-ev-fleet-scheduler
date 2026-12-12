"""The rules a data pack has to follow before anything of it is written.

They are the checks of the first validation stage in the baseline document:
primary keys, references, time windows, the road network, vehicle SOC and the
number of chargers, each against the manifest where it states one. The reference
results are checked against the rest of the pack: they name scenarios and tasks
that exist, and the summary says of a scenario what its task results hold. What
a single row has to satisfy on its own is left to the constraints of the tables,
which name the constraint a row breaks. The rules here cover what no constraint
of one row can see: a row against the other rows, a scenario as a whole, and
the pack against its manifest.
"""

import heapq
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from portev.persistence.master_data import DISTURBANCE_UNITS, FAULT_ENTITY_TYPES
from portev.persistence.pack.problem import Issue
from portev.persistence.pack.reader import RESULT_SPECS, SPECS, DataPack, key_of

# The travel matrix is a sum of the decimals of the edges, and so is the shortest
# path computed here; what is left is the rounding of floating point arithmetic.
TOLERANCE = 1e-6
# Rules that leave a table unusable: the rules that compare rows wait until they are fixed.
STRUCTURAL = frozenset({"file-missing", "column-missing"})
# What the target of a disturbance names. Two name one row of a table; the other
# two have no single target and use a fixed word.
DISTURBANCE_TARGETS = {
    "charger_outage": "charger",
    "vehicle_delay": "vehicle",
    "travel_time_surge": "all_edges",
    "urgent_task_surge": "task_arrival_stream",
}
# The manifest states the rule for the seeds in words; this is the one that is known.
SEED_RULE = "root_seed + zero_based_scenario_index"
# How many offenders a message names before it only counts the rest.
SHOWN = 5

_FILE = {
    spec.table.name: Path(spec.file).stem for spec in (*SPECS.values(), *RESULT_SPECS.values())
}
# Columns of scenarios.csv that state how many rows the other files have.
OWN_COUNTS = {
    "vehicle_count": "vehicle",
    "charger_count": "charger",
    "task_count": "task",
    "node_count": "network_node",
    "edge_count": "network_edge",
}
# The same, as the manifest states them for every scenario.
PACK_COUNTS = {
    "vehicle_count_per_scenario": "vehicle",
    "charger_count_per_scenario": "charger",
    "task_count_per_scenario": "task",
}


@dataclass
class ScenarioData:
    """Every row of one scenario, indexed where a rule looks rows up."""

    scenario_id: str
    shift_min: float
    nodes: dict[str, dict[str, Any]]
    edges: list[dict[str, Any]]
    legs: dict[tuple[str, str], dict[str, Any]]
    tasks: list[dict[str, Any]]
    vehicles: list[dict[str, Any]]
    chargers: list[dict[str, Any]]
    disturbances: list[dict[str, Any]]
    cases: list[dict[str, Any]]


def validate_pack(pack: DataPack) -> list[Issue]:
    """Everything that is wrong with the pack; empty when it can be written."""
    issues = list(pack.issues)
    if any(issue.rule in STRUCTURAL for issue in issues):
        return issues
    rows = {
        name: [row for row in table.rows if row is not None] for name, table in pack.tables.items()
    }
    scenarios = {row["scenario_id"]: row for row in rows["scenario"]}
    tasks_of: dict[str, set[str]] = defaultdict(set)
    for task in rows["task"]:
        tasks_of[task["scenario_id"]].add(task["task_id"])

    _primary_keys(pack, issues)
    _outside_scenarios(rows, scenarios, issues)
    _against_manifest(pack, rows, issues)
    _results(pack, scenarios, tasks_of, issues)
    for scenario_id in sorted(scenarios):
        data = _scenario(scenario_id, scenarios[scenario_id]["shift_length_min"], rows)
        _check_scenario(data, issues)
    return issues


# --- the whole pack -------------------------------------------------------------------------


def _primary_keys(pack: DataPack, issues: list[Issue]) -> None:
    for table in pack.tables.values():
        spec = SPECS[table.name]
        seen: set[tuple[str, ...]] = set()
        for cells in table.cells:
            key = tuple(cells[column.name] for column in spec.key_columns)
            if key in seen:
                name = key_of(cells, table.name)
                issues.append(Issue("primary-key", table.stem, name, f"{name} appears twice"))
            seen.add(key)


def _outside_scenarios(
    rows: dict[str, list[dict[str, Any]]], scenarios: dict[str, Any], issues: list[Issue]
) -> None:
    for name, table_rows in rows.items():
        for row in table_rows:
            if name != "scenario" and row["scenario_id"] not in scenarios:
                _add(
                    issues,
                    "scenario-reference",
                    name,
                    _key(name, row),
                    f"the scenario {row['scenario_id']} is not in scenarios.csv",
                )


def _against_manifest(
    pack: DataPack, rows: dict[str, list[dict[str, Any]]], issues: list[Issue]
) -> None:
    manifest = pack.manifest
    scenarios = rows["scenario"]

    _count(
        issues,
        "scenario-count",
        "",
        len(scenarios),
        manifest.get("scenario_count"),
        "scenarios in the pack",
    )
    regimes = Counter(row["load_regime"] for row in scenarios)
    for regime, expected in _mapping(manifest, "load_regime_counts").items():
        _count(
            issues,
            "load-regime-count",
            "",
            regimes[regime],
            expected,
            f"scenarios of regime {regime}",
        )

    shift = manifest.get("shift_length_min")
    # How many rows every other file has for each scenario.
    found = Counter(
        (row["scenario_id"], name) for name, table_rows in rows.items() for row in table_rows
    )
    scenario_table = pack.tables["scenario"]
    for row, cells in zip(scenario_table.rows, scenario_table.cells, strict=True):
        if row is None:
            continue  # already reported: a cell of the row is not what its column asks for
        key = _key("scenario", row)
        if shift is not None and row["shift_length_min"] != shift:
            _add(
                issues,
                "shift-length",
                "scenario",
                key,
                f"a shift of {row['shift_length_min']:g} minutes; the manifest says {shift}",
            )
        for column, table in OWN_COUNTS.items():
            if column in cells:
                _count(
                    issues,
                    "object-count",
                    key,
                    found[row["scenario_id"], table],
                    int(cells[column]),
                    f"rows of {_FILE[table]} for the scenario",
                )
        for column, table in PACK_COUNTS.items():
            if column in manifest:
                _count(
                    issues,
                    "objects-per-scenario",
                    key,
                    found[row["scenario_id"], table],
                    manifest[column],
                    f"rows of {_FILE[table]} for the scenario",
                )

    root = manifest.get("root_seed")
    if manifest.get("scenario_seed_rule") == SEED_RULE and isinstance(root, int):
        by_id = sorted(scenarios, key=lambda row: row["scenario_id"])
        for index, row in enumerate(by_id):
            if row["seed"] != root + index:
                _add(
                    issues,
                    "seed-rule",
                    "scenario",
                    _key("scenario", row),
                    f"a seed of {row['seed']}; the rule of the manifest gives {root + index}",
                )


def _mapping(manifest: dict[str, Any], key: str) -> dict[str, Any]:
    value = manifest.get(key)
    return value if isinstance(value, dict) else {}


def _results(
    pack: DataPack,
    scenarios: dict[str, Any],
    tasks_of: dict[str, set[str]],
    issues: list[Issue],
) -> None:
    """The reference results against the rest of the pack.

    The summary file is what the import makes the reference run of a scenario
    from, so a scenario with task results needs a row in it. A row of either
    file is checked only against what the pack says elsewhere: whether its
    scenario and task exist, and whether the summary counts what the task
    results hold.
    """
    summary = pack.results.get("kpi_result")
    summaries: dict[str, dict[str, Any]] = {}
    if summary is not None:
        for row in summary.rows:
            if row is None:
                continue  # already reported: a cell of the row is not what its column asks for
            scenario_id = row["scenario_id"]
            if scenario_id in summaries:
                _add(issues, "result-duplicate", "kpi_result", scenario_id, "appears twice")
            if scenario_id not in scenarios:
                _add(
                    issues,
                    "result-reference",
                    "kpi_result",
                    scenario_id,
                    f"the scenario {scenario_id} is not in scenarios.csv",
                )
            summaries[scenario_id] = row

    counted: Counter[str] = Counter()
    on_time: Counter[str] = Counter()
    results = pack.results.get("kpi_task_result")
    if results is not None:
        seen: set[tuple[str, str]] = set()
        for row in results.rows:
            if row is None:
                continue  # already reported
            scenario_id, task_id = row["scenario_id"], row["task_id"]
            if (scenario_id, task_id) in seen:
                _add(issues, "result-duplicate", "kpi_task_result", task_id, "appears twice")
            seen.add((scenario_id, task_id))
            if scenario_id not in scenarios:
                _add(
                    issues,
                    "result-reference",
                    "kpi_task_result",
                    task_id,
                    f"the scenario {scenario_id} is not in scenarios.csv",
                )
            elif task_id not in tasks_of[scenario_id]:
                _add(
                    issues,
                    "result-reference",
                    "kpi_task_result",
                    task_id,
                    f"the task {task_id} is not a task of the scenario {scenario_id}",
                )
            counted[scenario_id] += 1
            on_time[scenario_id] += row["on_time"]
        for scenario_id in sorted(counted):
            if scenario_id in scenarios and scenario_id not in summaries:
                _add(
                    issues,
                    "result-summary",
                    "kpi_task_result",
                    scenario_id,
                    f"{counted[scenario_id]} rows of task results and no row of the summary",
                )

    for scenario_id, row in sorted(summaries.items()):
        if scenario_id not in scenarios:
            continue  # nothing to compare the summary with
        scenario = scenarios[scenario_id]
        if row["task_count"] != counted[scenario_id]:
            _add(
                issues,
                "result-consistent",
                "kpi_result",
                scenario_id,
                f"task_count is {row['task_count']}; the task results have "
                f"{counted[scenario_id]} rows",
            )
        if row["on_time_tasks"] != on_time[scenario_id]:
            _add(
                issues,
                "result-consistent",
                "kpi_result",
                scenario_id,
                f"on_time_tasks is {row['on_time_tasks']}; {on_time[scenario_id]} rows of "
                "the task results are on time",
            )
        if row["seed"] != scenario["seed"]:
            _add(
                issues,
                "result-consistent",
                "kpi_result",
                scenario_id,
                f"a seed of {row['seed']}; scenarios.csv gives {scenario['seed']}",
            )
        if "load_regime" in row and row["load_regime"] != scenario["load_regime"]:
            _add(
                issues,
                "result-consistent",
                "kpi_result",
                scenario_id,
                f"a load regime of {row['load_regime']}; scenarios.csv gives "
                f"{scenario['load_regime']}",
            )


def _count(issues: list[Issue], rule: str, key: str, found: int, expected: Any, what: str) -> None:
    """Report when the pack has another number than the manifest states."""
    if isinstance(expected, int) and found != expected:
        _add(issues, rule, "scenario", key, f"{found} {what}; the manifest says {expected}")


# --- one scenario ---------------------------------------------------------------------------


def _scenario(
    scenario_id: str, shift_min: float, rows: dict[str, list[dict[str, Any]]]
) -> ScenarioData:
    """The rows of one scenario, indexed where the rules look rows up."""
    mine = {
        name: [row for row in table_rows if row["scenario_id"] == scenario_id]
        for name, table_rows in rows.items()
    }
    return ScenarioData(
        scenario_id=scenario_id,
        shift_min=shift_min,
        nodes={row["node_id"]: row for row in mine["network_node"]},
        edges=mine["network_edge"],
        legs={(row["from_node"], row["to_node"]): row for row in mine["travel_matrix"]},
        tasks=mine["task"],
        vehicles=mine["vehicle"],
        chargers=mine["charger"],
        disturbances=mine["disturbance_def"],
        cases=mine["data_quality_case"],
    )


def _check_scenario(data: ScenarioData, issues: list[Issue]) -> None:
    _edges(data, issues)
    if not _node_references(data, issues):
        # The rules of the network walk from node to node; they need every node named.
        _network(data, issues)
        _task_routes(data, issues)
    _task_windows(data, issues)
    _charger_windows(data, issues)
    _vehicle_soc(data, issues)
    _disturbances(data, issues)
    _cases(data, issues)


def _edges(data: ScenarioData, issues: list[Issue]) -> None:
    seen: set[tuple[str, str]] = set()
    for edge in data.edges:
        first, second = edge["from_node"], edge["to_node"]
        key = _key("network_edge", edge)
        if first == second:
            _add(issues, "edge-endpoints", "network_edge", key, "both ends are the same node")
        pair = (first, second) if first <= second else (second, first)
        if pair in seen:
            _add(
                issues, "edge-unique", "network_edge", key, f"{first} and {second} are joined twice"
            )
        seen.add(pair)


def _node_references(data: ScenarioData, issues: list[Issue]) -> bool:
    """Report every reference to a node the scenario does not have; True when there is one."""
    references: list[tuple[str, dict[str, Any], str]] = []
    for edge in data.edges:
        references += [("network_edge", edge, column) for column in ("from_node", "to_node")]
    for leg in data.legs.values():
        references += [("travel_matrix", leg, column) for column in ("from_node", "to_node")]
    for task in data.tasks:
        references += [("task", task, column) for column in ("origin_node", "destination_node")]
    references += [("vehicle", vehicle, "initial_node") for vehicle in data.vehicles]
    references += [("charger", charger, "node_id") for charger in data.chargers]
    broken = False
    for table, row, column in references:
        if row[column] not in data.nodes:
            _add(
                issues,
                "node-reference",
                table,
                _key(table, row),
                f"{column} {row[column]} is not a node of the scenario",
            )
            broken = True
    return broken


def _network(data: ScenarioData, issues: list[Issue]) -> None:
    key = data.scenario_id
    pairs = {(first, second) for first in data.nodes for second in data.nodes}
    missing = pairs - set(data.legs)
    extra = set(data.legs) - pairs
    if missing or extra:
        _add(
            issues,
            "matrix-complete",
            "travel_matrix",
            key,
            f"{len(missing)} of {len(pairs)} pairs of nodes have no row, "
            f"and {len(extra)} rows name another pair",
        )
        return

    adjacency = _adjacency(data)
    unreachable = [
        (first, second)
        for first in sorted(data.nodes)
        for second in sorted(data.nodes)
        if second not in _reach(adjacency, first)
    ]
    if unreachable:
        _add(
            issues,
            "network-connected",
            "network_edge",
            key,
            f"{len(unreachable)} ordered pairs of nodes are not joined by a route, "
            f"for example {_example(unreachable)}",
        )
        return

    worst: tuple[float, str, str, str] | None = None
    count = 0
    for first in sorted(data.nodes):
        for second, (distance, minutes) in _shortest(adjacency, first).items():
            leg = data.legs[first, second]
            for column, expected in (
                ("empty_distance_km", distance),
                ("loaded_distance_km", distance),
                ("empty_travel_min", minutes),
            ):
                gap = abs(leg[column] - expected)
                if gap > TOLERANCE:
                    count += 1
                    if worst is None or gap > worst[0]:
                        worst = (gap, first, second, column)
    if worst is not None:
        gap, first, second, column = worst
        _add(
            issues,
            "matrix-shortest-path",
            "travel_matrix",
            key,
            f"{count} values differ from the shortest path over the edges; "
            f"the most is {column} from {first} to {second}, by {gap:.6g}",
        )


def _adjacency(data: ScenarioData) -> dict[str, list[tuple[str, float, float]]]:
    """For every node, where an empty truck can move from it: node, kilometres, minutes."""
    adjacency: dict[str, list[tuple[str, float, float]]] = {node: [] for node in data.nodes}
    for edge in data.edges:
        distance, minutes = edge["distance_km"], edge["travel_min_empty"]
        adjacency[edge["from_node"]].append((edge["to_node"], distance, minutes))
        if edge["direction"] == "bidirectional":
            adjacency[edge["to_node"]].append((edge["from_node"], distance, minutes))
    return adjacency


def _reach(adjacency: dict[str, list[tuple[str, float, float]]], source: str) -> set[str]:
    seen = {source}
    queue = [source]
    while queue:
        for other, _, _ in adjacency[queue.pop()]:
            if other not in seen:
                seen.add(other)
                queue.append(other)
    return seen


def _shortest(
    adjacency: dict[str, list[tuple[str, float, float]]], source: str
) -> dict[str, tuple[float, float]]:
    """Kilometres and minutes of the shortest path from `source` to every node.

    A path is shorter when it is nearer and, among the equally near, when it is
    faster, so the result does not depend on the order of the edges.
    """
    best: dict[str, tuple[float, float]] = {source: (0.0, 0.0)}
    queue: list[tuple[float, float, str]] = [(0.0, 0.0, source)]
    while queue:
        distance, minutes, node = heapq.heappop(queue)
        if (distance, minutes) > best[node]:
            continue
        for other, edge_distance, edge_minutes in adjacency[node]:
            reached = (distance + edge_distance, minutes + edge_minutes)
            if other not in best or reached < best[other]:
                best[other] = reached
                heapq.heappush(queue, (*reached, other))
    return best


def _task_routes(data: ScenarioData, issues: list[Issue]) -> None:
    for task in data.tasks:
        leg = data.legs.get((task["origin_node"], task["destination_node"]))
        if leg is None:
            continue
        key = _key("task", task)
        if abs(task["loaded_distance_km"] - leg["loaded_distance_km"]) > TOLERANCE:
            _add(
                issues,
                "task-route",
                "task",
                key,
                f"a loaded distance of {task['loaded_distance_km']} km; the route between "
                f"the same nodes has {leg['loaded_distance_km']} km",
            )
        if task["loaded_travel_min"] < leg["empty_travel_min"] - TOLERANCE:
            _add(
                issues,
                "task-route",
                "task",
                key,
                f"{task['loaded_travel_min']} minutes loaded; the route between the same "
                f"nodes takes {leg['empty_travel_min']} minutes empty",
            )


def _task_windows(data: ScenarioData, issues: list[Issue]) -> None:
    for task in data.tasks:
        release, deadline = task["release_min"], task["deadline_min"]
        if not 0 <= release < deadline <= data.shift_min:
            _add(
                issues,
                "task-window",
                "task",
                _key("task", task),
                f"released at {release:g} and due at {deadline:g} minutes; the release has "
                f"to come first, and both within the shift of {data.shift_min:g} minutes",
            )


def _charger_windows(data: ScenarioData, issues: list[Issue]) -> None:
    for charger in data.chargers:
        start, end = charger["available_from_min"], charger["available_to_min"]
        if not 0 <= start < end <= data.shift_min:
            _add(
                issues,
                "charger-window",
                "charger",
                _key("charger", charger),
                f"available from {start:g} to {end:g} minutes; the start has to come first, "
                f"and both within the shift of {data.shift_min:g} minutes",
            )


def _vehicle_soc(data: ScenarioData, issues: list[Issue]) -> None:
    for vehicle in data.vehicles:
        initial, reserve = vehicle["initial_soc_pct"], vehicle["reserve_soc_pct"]
        if not reserve <= initial <= 100:
            _add(
                issues,
                "vehicle-soc",
                "vehicle",
                _key("vehicle", vehicle),
                f"starts at {initial:g}% with a reserve of {reserve:g}%; a vehicle starts "
                "neither below its reserve nor above 100%",
            )


def _disturbances(data: ScenarioData, issues: list[Issue]) -> None:
    targets = {
        "charger": {charger["charger_id"] for charger in data.chargers},
        "vehicle": {vehicle["vehicle_id"] for vehicle in data.vehicles},
    }
    for event in data.disturbances:
        key = _key("disturbance_def", event)
        start, duration = event["start_min"], event["duration_min"]
        inside = start >= 0 and duration > 0 and start + duration <= data.shift_min
        if not inside:
            _add(
                issues,
                "disturbance-window",
                "disturbance_def",
                key,
                f"from {start:g} for {duration:g} minutes; it has to last, and to end "
                f"within the shift of {data.shift_min:g} minutes",
            )
        if event["unit"] != DISTURBANCE_UNITS.get(event["event_type"]):
            continue  # a type or unit the tables refuse anyway
        expected = DISTURBANCE_TARGETS[event["event_type"]]
        known = targets.get(expected, {expected})
        if event["target_id"] not in known:
            _add(
                issues,
                "disturbance-target",
                "disturbance_def",
                key,
                f"the target {event['target_id']!r} is not "
                + (
                    f"a {expected} of the scenario"
                    if expected in targets
                    else f"the word {expected!r}"
                ),
            )


def _cases(data: ScenarioData, issues: list[Issue]) -> None:
    entities = {
        "task": {task["task_id"] for task in data.tasks},
        "vehicle": {vehicle["vehicle_id"] for vehicle in data.vehicles},
        "charger": {charger["charger_id"] for charger in data.chargers},
    }
    for case in data.cases:
        entity_type = FAULT_ENTITY_TYPES.get(case["fault_type"])
        if entity_type is None:
            continue  # a fault the tables refuse anyway
        key = _key("data_quality_case", case)
        if case["entity_id"] not in entities[entity_type]:
            _add(
                issues,
                "case-reference",
                "data_quality_case",
                key,
                f"the entity {case['entity_id']!r} is not a {entity_type} of the scenario",
            )
        if case["fault_type"] == "duplicate_task" and case["injected_value"] != case["entity_id"]:
            _add(
                issues,
                "case-reference",
                "data_quality_case",
                key,
                f"plants the task {case['injected_value']!r} on {case['entity_id']!r}; "
                "a duplicated record carries the same task",
            )


# --- messages -------------------------------------------------------------------------------


def _add(issues: list[Issue], rule: str, table: str, key: str, message: str) -> None:
    issues.append(Issue(rule, _FILE.get(table, table), key, message))


def _key(table: str, row: dict[str, Any]) -> str:
    """What a row is called in messages: its primary key, or its only column for a scenario."""
    names = [column.name for column in SPECS[table].table.primary_key.columns]
    if len(names) > 1:
        names = [name for name in names if name != "scenario_id"]
    return "/".join(str(row[name]) for name in names)


def _example(pairs: Iterable[tuple[str, str]]) -> str:
    shown = [f"{first} to {second}" for first, second in list(pairs)[:SHOWN]]
    return ", ".join(shown)
