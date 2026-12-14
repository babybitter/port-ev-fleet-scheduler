"""Contract tests.

The example documents under contracts/examples/ are shared with the TypeScript
side (web/src/shared/api/contracts.test.ts): here each one must satisfy both
its JSON Schema and the generated Python model, and survive a round trip.
"""

import csv
import functools
import json
from collections.abc import Callable, Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any, get_args

import pytest
from jsonschema import Draft202012Validator, validators
from jsonschema.protocols import Validator
from pydantic import BaseModel, RootModel, TypeAdapter, ValidationError

from portev import contracts
from portev.contracts import generated
from portev.contracts.generated import sim_event_v1

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
DATASET = ROOT / "docs" / "数据集"
DESIGN = ROOT / "docs" / "全新系统搭建方案-2-核心模块构建方案.md"

SCHEMA_NAMES = [path.name for path in sorted((CONTRACTS / "schemas").glob("*.json"))]
EXAMPLE_NAMES = [path.name for path in sorted((CONTRACTS / "examples").glob("*.json"))]

ROOT_MODELS: dict[str, type[BaseModel]] = {
    "scenario.v1.json": contracts.Scenario,
    "kpi-summary.v1.json": contracts.KpiSummary,
    "kpi-task-result.v1.json": contracts.KpiTaskResult,
    "charging-problem.v1.json": contracts.ChargingProblem,
    "charging-plan.v1.json": contracts.ChargingPlan,
    "error.v1.json": contracts.ErrorResponse,
    "session.v1.json": contracts.Session,
    "session-request.v1.json": contracts.SessionRequest,
    "command.v1.json": contracts.Command,
    "command-request.v1.json": contracts.CommandRequest,
    "run-request.v1.json": contracts.RunRequest,
    "advance-request.v1.json": contracts.AdvanceRequest,
    "accepted.v1.json": contracts.Accepted,
    "job.v1.json": contracts.Job,
    "run.v1.json": contracts.Run,
    "capabilities.v1.json": contracts.Capabilities,
    "event-page.v1.json": contracts.EventPage,
    "snapshot.v1.json": contracts.Snapshot,
}
UNIONS: dict[str, Callable[[object], BaseModel]] = {
    "sim-event.v1.json": contracts.parse_event,
    "config.v1.json": contracts.parse_config_version,
    "worker-request.v1.json": contracts.parse_worker_request,
    "worker-reply.v1.json": contracts.parse_worker_reply,
    "ws-request.v1.json": contracts.parse_ws_request,
    "ws-frame.v1.json": contracts.parse_ws_frame,
}
"""The schemas whose root is a union told apart by a field: parsed by the hand-written union."""


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@functools.cache
def schema(name: str) -> dict[str, Any]:
    return load(CONTRACTS / "schemas" / name)


@functools.cache
def validator(name: str) -> Validator:
    return validators.validator_for(schema(name))(schema(name))


def schema_of(example: str) -> str:
    """Name of the schema an example file belongs to: config.v1--solver.json -> config.v1.json."""
    stem = example.split("--", 1)[0]
    return stem if "--" not in example else f"{stem}.json"


def catalog() -> dict[str, Any]:
    return load(CONTRACTS / "events" / "catalog.v1.json")


def parse(schema_name: str, instance: object) -> BaseModel:
    """Parse one instance with the Python model generated from the schema."""
    if schema_name in UNIONS:
        return UNIONS[schema_name](instance)
    return ROOT_MODELS[schema_name].model_validate(instance)


# --- schemas and catalog -----------------------------------------------------------------


def test_schemas_are_valid_json_schema_published_under_their_name() -> None:
    for name in SCHEMA_NAMES:
        validators.validator_for(schema(name)).check_schema(schema(name))
        assert schema(name)["$id"].endswith(f"contracts/schemas/{name}")


def test_catalog_is_valid_and_lists_every_event_variant_in_schema_order() -> None:
    events = catalog()
    Draft202012Validator(load(CONTRACTS / "events" / "catalog.schema.json")).validate(events)

    definitions = schema("sim-event.v1.json")["$defs"]
    variants = [
        ref["$ref"].removeprefix("#/$defs/") for ref in schema("sim-event.v1.json")["oneOf"]
    ]
    assert [event["type"] for event in events["events"]] == [
        definitions[variant]["allOf"][1]["properties"]["type"]["const"] for variant in variants
    ]
    for event, variant in zip(events["events"], variants, strict=True):
        payload = definitions[variant]["allOf"][1]["properties"]["payload"]["$ref"]
        assert payload == f"#/$defs/{event['payload']}", event["type"]
        assert event["category"] in {category["key"] for category in events["categories"]}


# --- examples ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", EXAMPLE_NAMES)
def test_examples_satisfy_the_schema_and_round_trip_through_the_model(name: str) -> None:
    document = load(CONTRACTS / "examples" / name)
    schema_name = schema_of(name)
    for instance in document if isinstance(document, list) else [document]:
        validator(schema_name).validate(instance)

        model = parse(schema_name, instance)
        # A field the example leaves out stays out: the model adds nothing. A
        # date and time is compared as it is written, which is how it is sent.
        assert model.model_dump(mode="json", exclude_unset=True) == instance
        dumped = TypeAdapter(type(model)).dump_json(model, exclude_unset=True)
        assert json.loads(dumped) == instance


def test_every_event_type_has_an_example() -> None:
    events = load(CONTRACTS / "examples" / "sim-event.v1.json")
    assert {event["type"] for event in events} == set(contracts.EVENT_TYPES)
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))


def test_the_frames_of_the_design_document_parse() -> None:
    outage = contracts.parse_event(
        {
            "seq": 1841,
            "t": 121.05,
            "type": "charger.outage",
            "entity": "S003-C02",
            "payload": {"until_min": 185.98},
        }
    )
    low = contracts.parse_event(
        {
            "seq": 1842,
            "t": 121.05,
            "type": "soc.low",
            "entity": "S003-V01",
            "payload": {"soc_pct": 18.4},
        }
    )
    assert isinstance(outage, contracts.ChargerOutageEvent)
    assert outage.payload.until_min == 185.98
    assert isinstance(low, contracts.SocLowEvent)


# --- discriminated unions ----------------------------------------------------------------


def test_event_union_reaches_every_event_class() -> None:
    union, *_ = get_args(contracts.SimEvent)
    classes = {
        cls
        for cls in vars(sim_event_v1).values()
        if isinstance(cls, type)
        and issubclass(cls, BaseModel)
        and not issubclass(cls, RootModel)
        and cls.__name__.endswith("Event")
    }
    assert set(get_args(union)) == classes


def test_event_of_an_unknown_type_is_rejected() -> None:
    event = {"seq": 1, "t": 0.0, "type": "task.exploded", "entity": "S003-T003", "payload": {}}
    with pytest.raises(ValidationError, match=r"task\.exploded"):
        contracts.parse_event(event)


def test_event_with_the_payload_of_another_type_is_rejected() -> None:
    event = {
        "seq": 1,
        "t": 0.0,
        "type": "task.completed",
        "entity": "S003-T003",
        "payload": {"until_min": 5.0},
    }
    with pytest.raises(ValidationError):
        contracts.parse_event(event)


def test_event_with_a_missing_or_unknown_field_is_rejected() -> None:
    completed = next(
        event
        for event in load(CONTRACTS / "examples" / "sim-event.v1.json")
        if event["type"] == "task.completed"
    )
    without_entity = {key: value for key, value in completed.items() if key != "entity"}
    with pytest.raises(ValidationError):
        contracts.parse_event(without_entity)
    with pytest.raises(ValidationError):
        contracts.parse_event(completed | {"note": "not part of the contract"})


def test_config_profile_with_the_payload_of_another_kind_is_rejected() -> None:
    weights = load(CONTRACTS / "examples" / "config.v1.json")
    with pytest.raises(ValidationError):
        contracts.parse_config_version(weights | {"kind": "solver"})


def test_charging_problem_rejects_a_negative_state_of_charge() -> None:
    problem = load(CONTRACTS / "examples" / "charging-problem.v1.json")
    problem["vehicles"][0]["soc_pct"] = 101.0
    with pytest.raises(ValidationError):
        contracts.ChargingProblem.model_validate(problem)


# --- what passes between the API and the worker ----------------------------------------------


@pytest.mark.parametrize(
    ("schema_name", "union"),
    [
        ("worker-request.v1.json", contracts.WorkerRequest),
        ("worker-reply.v1.json", contracts.WorkerReply),
        ("ws-request.v1.json", contracts.WsRequest),
        ("ws-frame.v1.json", contracts.WsFrame),
    ],
)
def test_the_unions_of_the_worker_reach_every_variant_of_their_contract(
    schema_name: str, union: Any
) -> None:
    variants, *_ = get_args(union)
    declared = {ref["$ref"].removeprefix("#/$defs/") for ref in schema(schema_name)["oneOf"]}
    assert {cls.__name__ for cls in get_args(variants)} == declared


def test_the_unions_cover_every_root_schema() -> None:
    # A schema whose root is a model is in ROOT_MODELS; one whose root is a union is in UNIONS.
    assert set(ROOT_MODELS) | set(UNIONS) == set(SCHEMA_NAMES)
    assert not set(ROOT_MODELS) & set(UNIONS)


def test_a_request_with_the_fields_of_another_op_is_refused() -> None:
    with pytest.raises(ValidationError):
        contracts.parse_worker_request({"request_id": "Q-1", "op": "run.cancel", "to_min": 3.0})


def test_a_reply_of_an_unknown_kind_is_refused() -> None:
    with pytest.raises(ValidationError, match="progress"):
        contracts.parse_worker_reply({"kind": "progress", "request_id": "Q-1"})


def test_a_batch_with_a_field_the_contract_does_not_have_is_refused() -> None:
    batch = next(
        reply
        for reply in load(CONTRACTS / "examples" / "worker-reply.v1.json")
        if reply["kind"] == "batch"
    )
    with pytest.raises(ValidationError):
        contracts.parse_worker_reply(batch | {"progress": 0.5})


def replies() -> list[dict[str, Any]]:
    return load(CONTRACTS / "examples" / "worker-reply.v1.json")


def test_the_events_of_a_batch_are_read_against_the_event_contract() -> None:
    batch = next(reply for reply in replies() if reply["kind"] == "batch")
    parsed = contracts.parse_worker_reply(batch)
    assert isinstance(parsed, contracts.Batch)

    events = contracts.the_events(parsed.events)

    assert [event.type for event in events] == [event["type"] for event in batch["events"]]
    assert [event.model_dump(exclude_unset=True) for event in events] == batch["events"]


def test_an_event_whose_payload_is_not_its_type_is_refused_when_its_batch_is_read() -> None:
    batch = next(reply for reply in replies() if reply["kind"] == "batch")
    batch = deepcopy(batch)
    # The envelope is well formed whatever the payload holds; the event contract is not.
    batch["events"][3]["payload"] = {"until_min": 5.0}
    parsed = contracts.parse_worker_reply(batch)
    assert isinstance(parsed, contracts.Batch)

    with pytest.raises(ValidationError):
        contracts.the_events(parsed.events)


@pytest.mark.parametrize("schema_name", ["worker-reply.v1.json", "event-page.v1.json"])
def test_an_event_is_written_the_same_way_by_every_contract_that_carries_one(
    schema_name: str,
) -> None:
    the_event = schema("sim-event.v1.json")["$defs"]["EventEnvelope"]
    elsewhere = schema(schema_name)["$defs"]["EventEnvelope"]
    for part in ("type", "required", "properties", "additionalProperties"):
        assert elsewhere[part] == the_event[part], part


def test_what_a_worker_says_of_itself_is_what_the_api_tells_of_it() -> None:
    said = next(reply for reply in replies() if reply["kind"] == "capabilities")
    parsed = contracts.parse_worker_reply(said)
    assert isinstance(parsed, contracts.CapabilitiesReply)

    told = contracts.the_capabilities(parsed)

    assert told.model_dump() == load(CONTRACTS / "examples" / "capabilities.v1.json")


# --- public API --------------------------------------------------------------------------


def test_public_names_exist_and_cover_the_generated_models() -> None:
    for name in contracts.__all__:
        assert hasattr(contracts, name), name
    model_names = {
        cls.__name__
        for module_name in ("sim_event_v1", "config_v1")
        for cls in vars(getattr(generated, module_name)).values()
        if isinstance(cls, type)
        and issubclass(cls, BaseModel)
        and cls.__name__.endswith(("Event", "Payload"))
    }
    assert model_names <= set(contracts.__all__)


def test_event_catalog_constants_follow_the_catalog_file() -> None:
    events = catalog()
    assert events["version"] == contracts.EVENT_CATALOG_VERSION
    assert tuple(event["type"] for event in events["events"]) == contracts.EVENT_TYPES
    info = contracts.EVENT_INFO["charger.outage"]
    assert (info.category, info.subject, info.payload) == (
        "facility",
        "charger",
        "ChargerOutagePayload",
    )


# --- the design document -----------------------------------------------------------------


def design_schema(title: str) -> dict[str, Any]:
    """The JSON block of the design document that defines `title`."""
    text = DESIGN.read_text(encoding="utf-8")
    at = text.index(f'"title": "{title}"')
    start = text.rindex("```json", 0, at) + len("```json")
    return json.loads(text[start : text.index("```", start)])


def test_charging_schemas_match_the_design_document() -> None:
    for name, title in (
        ("charging-problem.v1.json", "ChargingProblem"),
        ("charging-plan.v1.json", "ChargingPlan"),
    ):
        designed = design_schema(title)
        contracted = schema(name)
        # Where a schema is published and what it is for are added here.
        for key in ("$id", "description"):
            designed.pop(key, None)
            contracted.pop(key, None)
        if title == "ChargingProblem":
            # The one deliberate difference, recorded in docs/adr/0008.
            base_load = contracted["$defs"]["station"]["properties"]["base_load_kw"]
            designed["$defs"]["station"]["properties"]["base_load_kw"]["items"].pop("minimum")
            base_load.pop("description")
        assert contracted == designed, name


# --- the dataset -------------------------------------------------------------------------


# CSV file -> definition its rows must fit, CSV columns that are not fields of
# the definition, fields the CSV does not provide, and renamed columns.
DATASET_TABLES: dict[str, tuple[str, set[str], set[str], dict[str, str]]] = {
    "scenarios.csv": (
        "Scenario",
        {"vehicle_count", "charger_count", "task_count", "node_count", "edge_count"},
        {
            "nodes",
            "edges",
            "travel_matrix",
            "tasks",
            "vehicles",
            "stations",
            "chargers",
            "tariff",
            "disturbances",
            "quality_cases",
        },
        {},
    ),
    "nodes.csv": ("Node", {"scenario_id"}, set(), {}),
    "network_edges.csv": ("Edge", {"scenario_id"}, set(), {}),
    "travel_matrix.csv": ("TravelLeg", {"scenario_id"}, set(), {}),
    "tasks.csv": ("Task", {"scenario_id"}, set(), {}),
    "vehicles.csv": ("Vehicle", {"scenario_id"}, set(), {}),
    "chargers.csv": ("Charger", {"scenario_id"}, {"station_id"}, {}),
    "scenario_events.csv": ("Disturbance", {"scenario_id"}, set(), {}),
    "data_quality_cases.csv": ("DataQualityCase", {"scenario_id"}, set(), {}),
    "baseline_task_results.csv": ("KpiTaskResult", set(), set(), {}),
    "baseline_summary.csv": (
        "KpiSummary",
        {"baseline_policy"},
        {
            "run_id",
            "unassigned_tasks",
            "energy_cost",
            "peak_charge_power_kw",
            "vehicle_utilization_pct",
            "replan_latency_ms",
            "quality_handling_rate_pct",
        },
        {"baseline_policy": "policy", "mean_tardiness_min_all_completed": "mean_tardiness_min"},
    ),
}
TABLE_SCHEMA = {
    "Scenario": "scenario.v1.json",
    "Node": "scenario.v1.json",
    "Edge": "scenario.v1.json",
    "TravelLeg": "scenario.v1.json",
    "Task": "scenario.v1.json",
    "Vehicle": "scenario.v1.json",
    "Charger": "scenario.v1.json",
    "Disturbance": "scenario.v1.json",
    "DataQualityCase": "scenario.v1.json",
    "KpiTaskResult": "kpi-task-result.v1.json",
    "KpiSummary": "kpi-summary.v1.json",
}


def definition(name: str) -> dict[str, Any]:
    whole = schema(TABLE_SCHEMA[name])
    return whole if whole["title"] == name else whole["$defs"][name]


def rows(name: str) -> Iterator[dict[str, str]]:
    with (DATASET / name).open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def typed(row: dict[str, str], name: str, renames: dict[str, str]) -> dict[str, Any]:
    """The row with CSV text turned into the JSON types of the definition."""
    properties = definition(name)["properties"]
    values: dict[str, Any] = {}
    for column, text in row.items():
        field = renames.get(column, column)
        if field not in properties:
            continue
        if text == "":
            values[field] = None
            continue
        kinds = properties[field].get("type", [])
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if "integer" in kinds:
            values[field] = int(text)
        elif "number" in kinds:
            values[field] = float(text)
        elif "boolean" in kinds:
            values[field] = text == "1"
        else:
            values[field] = text
    return values


@pytest.mark.parametrize("name", DATASET_TABLES)
def test_dataset_columns_are_the_fields_of_the_contract(name: str) -> None:
    definition_name, csv_only, model_only, renames = DATASET_TABLES[name]
    columns = {renames.get(column, column) for column in next(iter(rows(name)))}
    assert columns - csv_only == set(definition(definition_name)["properties"]) - model_only


@pytest.mark.parametrize("name", DATASET_TABLES)
def test_every_dataset_row_fits_the_contract(name: str) -> None:
    definition_name, _, model_only, renames = DATASET_TABLES[name]
    model = ROOT_MODELS[TABLE_SCHEMA[definition_name]] if definition_name in ROOT_MODELS else None
    count = 0
    for row in rows(name):
        values = typed(row, definition_name, renames)
        if definition_name == "Scenario":
            values = {key: value for key, value in values.items() if key not in model_only}
            values |= {key: [] for key in model_only}
        if definition_name == "KpiSummary":
            # The dataset names its fixed baseline in words; the ladder calls it fcfs_baseline.
            values["policy"] = "fcfs_baseline"
        if definition_name == "KpiSummary":
            values |= {
                "run_id": "RUN-BASELINE",
                "unassigned_tasks": 0,
                "energy_cost": 0.0,
                "peak_charge_power_kw": 0.0,
                "vehicle_utilization_pct": 0.0,
                "replan_latency_ms": {"p50": None, "p95": None, "max": None},
                "quality_handling_rate_pct": 100.0,
            }
        if definition_name == "Charger":
            values |= {"station_id": "ST-DEFAULT"}
        if model is not None:
            model.model_validate(values)
        else:
            row_validator = Draft202012Validator(definition(definition_name))
            row_validator.validate(values)
        count += 1
    assert count > 0


def test_dataset_row_counts_match_the_manifest() -> None:
    manifest = load(DATASET / "manifest.json")
    expected = manifest["row_counts_excluding_headers"]
    total = 0
    for name, count in expected.items():
        actual = sum(1 for _ in rows(name))
        assert actual == count, name
        total += actual
    assert total == 8640


def test_openapi_snapshot_is_what_the_api_serves() -> None:
    from portev.api.app import create_app

    assert load(CONTRACTS / "openapi" / "openapi.json") == create_app().openapi()
