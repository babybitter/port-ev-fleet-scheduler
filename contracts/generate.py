"""Generate code from the contracts in this directory.

    uv run python contracts/generate.py           rewrite the generated files
    uv run python contracts/generate.py --check   exit with 1 if they are out of date

Sources, edited by hand                     Generated, never edited by hand
contracts/schemas/*.json                    libs/contracts/src/portev/contracts/generated/*.py
                                            web/src/shared/api/generated/*.ts
contracts/events/catalog.v1.json            .../generated/event_catalog.py
                                            .../generated/event-catalog.ts
                                            contracts/events/catalog.v1.md
contracts/examples/*.json                   .../generated/examples.ts
apps/api (create_app().openapi())           contracts/openapi/openapi.json
                                            .../generated/openapi.ts

Continuous integration runs the check, so a commit that changes a source without
regenerating fails there. The generated files depend on the sources only: the
model generator's timestamp is dropped and nothing else varies between runs.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import jsonschema
from jsonschema.protocols import Validator

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS = ROOT / "contracts"
SCHEMA_DIR = CONTRACTS / "schemas"
EXAMPLE_DIR = CONTRACTS / "examples"
EVENT_CATALOG = CONTRACTS / "events" / "catalog.v1.json"
EVENT_CATALOG_SCHEMA = CONTRACTS / "events" / "catalog.schema.json"
EVENT_CATALOG_MD = CONTRACTS / "events" / "catalog.v1.md"
OPENAPI_JSON = CONTRACTS / "openapi" / "openapi.json"
WEB = ROOT / "web"
PY_GENERATED = ROOT / "libs/contracts/src/portev/contracts/generated"
TS_GENERATED = WEB / "src/shared/api/generated"

# Directories the generator owns. Any other file in them fails the check.
MANAGED_DIRS = (PY_GENERATED, TS_GENERATED)

# Every schema is published under this prefix, so that `$id` is a retrievable URL.
SCHEMA_ID_PREFIX = (
    "https://raw.githubusercontent.com/babybitter/port-ev-fleet-scheduler/main/contracts/"
)

# The model generator stamps its header with the time of the run.
GENERATED_TIMESTAMP = re.compile(r"^# +timestamp: .*\n", flags=re.MULTILINE)


class ContractError(Exception):
    """A contract is malformed or a generator failed."""


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def shown(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def run(command: list[str], stdin: str | None = None) -> str:
    """Run a command from the repository root and return what it printed, or raise."""
    result = subprocess.run(
        command,
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        raise ContractError(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"{result.stdout}{result.stderr}"
        )
    return result.stdout


def executable(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ContractError(
            f"{name} was not found on PATH. Install the toolchain with"
            " `bash infra/scripts/bootstrap.sh`; on Windows run it from Git Bash."
        )
    return path


def node_script(package: str) -> str:
    """Path of the command line entry of a package installed in web/."""
    manifest = read_json(WEB / "node_modules" / package / "package.json")
    bins: dict[str, str] = manifest["bin"]
    entry = bins.get(package, next(iter(bins.values())))
    return (WEB / "node_modules" / package / entry).resolve().as_posix()


def validator_for(schema: dict[str, Any]) -> Validator:
    """A validator for `schema`, after checking that `schema` is valid JSON Schema."""
    validator_class = jsonschema.validators.validator_for(schema)
    validator_class.check_schema(schema)
    return validator_class(schema)


def first_error(instance: Any, schema: dict[str, Any]) -> str | None:
    error = next(validator_for(schema).iter_errors(instance), None)
    if error is None:
        return None
    return f"{error.message} at {list(error.absolute_path)}"


def quoted(value: str) -> str:
    """A string literal that is valid in both Python and TypeScript."""
    return json.dumps(value, ensure_ascii=False)


# --- schemas -----------------------------------------------------------------------------


def load_schemas() -> dict[Path, dict[str, Any]]:
    schemas = {}
    for path in sorted(SCHEMA_DIR.glob("*.json")):
        schema = read_json(path)
        validator_for(schema)
        expected_id = SCHEMA_ID_PREFIX + "schemas/" + path.name
        if schema.get("$id") != expected_id:
            raise ContractError(f"{shown(path)}: `$id` must be {expected_id}")
        if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", schema.get("title", "")):
            raise ContractError(f"{shown(path)}: `title` must be a model name such as Scenario")
        schemas[path] = schema
    return schemas


def schema_of_example(path: Path, schemas: Mapping[Path, dict[str, Any]]) -> Path | None:
    """The schema an example file belongs to.

    An example is named after its schema. Further examples of the same schema add
    `--` and a case name: config.v1.json, config.v1--solver.json.
    """
    case = path.name.removesuffix(".json").split("--", 1)[0]
    return SCHEMA_DIR / f"{case}.json" if (SCHEMA_DIR / f"{case}.json") in schemas else None


def validate_examples(schemas: Mapping[Path, dict[str, Any]]) -> None:
    """Every example file is checked against the schema it is named after.

    An example file holds one instance, or an array of instances when a schema
    has several shapes worth showing, such as every event type.
    """
    for path in sorted(EXAMPLE_DIR.glob("*.json")):
        schema_path = schema_of_example(path, schemas)
        if schema_path is None:
            raise ContractError(f"{shown(path)}: there is no schema with this name")
        instance = read_json(path)
        for case in instance if isinstance(instance, list) else [instance]:
            problem = first_error(case, schemas[schema_path])
            if problem is not None:
                raise ContractError(f"{shown(path)}: {problem}")


def flatten(schema: dict[str, Any]) -> dict[str, Any]:
    """Merge every variant of a discriminated union into one standalone object.

    A variant is written as `allOf: [envelope, narrowing]`, which says that it has
    the fields of the envelope with `type` and `payload` narrowed. Fed to a code
    generator as such, it becomes a subclass that narrows fields of its base:
    a type error in Python under the type checker. Merged, it becomes a flat
    model in Python and a flat interface in TypeScript, and both narrow unions
    of them by `type`. The merged object accepts exactly the same instances.

    A variant that has fields of its own besides the envelope's says so with
    `unevaluatedProperties: false`: the envelope cannot say `additionalProperties:
    false`, as that would refuse the fields of the variant. The rule is carried
    over to the merged object in its place.
    """
    flattened = copy.deepcopy(schema)
    definitions = flattened.get("$defs", {})
    for definition in definitions.values():
        parts = definition.get("allOf", [])
        if len(parts) != 2 or "$ref" not in parts[0] or "properties" not in parts[1]:
            continue
        name = parts[0]["$ref"].removeprefix("#/$defs/")
        if parts[0]["$ref"] != f"#/$defs/{name}" or name not in definitions:
            raise ContractError("allOf must refer to a definition of the same schema")
        envelope, narrowing = definitions[name], parts[1]
        definition["properties"] = {
            **envelope.get("properties", {}),
            **narrowing["properties"],
        }
        required = list(envelope.get("required", []))
        definition["required"] = required + [
            item for item in narrowing.get("required", []) if item not in required
        ]
        if "additionalProperties" in envelope:
            definition["additionalProperties"] = envelope["additionalProperties"]
        if definition.get("unevaluatedProperties") is False:
            # The variant admits its own fields and the envelope's, and no others. In
            # the schema this has to be said across the two parts, which only
            # `unevaluatedProperties` can; merged, it is the plain rule again.
            definition["additionalProperties"] = False
            del definition["unevaluatedProperties"]
        del definition["allOf"]
    return flattened


# --- Python ------------------------------------------------------------------------------


def python_module_name(schema_path: Path) -> str:
    """Module of a schema: the file name with separators that Python accepts."""
    return re.sub(r"[.-]", "_", schema_path.stem) + ".py"


PY_HEADER = (
    '"""Code generated from contracts/ by contracts/generate.py. Do not edit it.\n'
    "\n"
    "Import from `portev.contracts` instead of from this package.\n"
    '"""\n'
)


def generate_python(
    schemas: Mapping[Path, dict[str, Any]], modules: Mapping[str, str]
) -> dict[Path, str]:
    """Pydantic models plus `modules`, linted and formatted like hand-written code."""
    ruff = Path(sys.executable).with_name("ruff.exe" if os.name == "nt" else "ruff")
    # The same settings as for the rest of the code. The exemption from the line
    # length limit mirrors the per-file-ignores entry of pyproject.toml for the
    # generated package; here the files are not yet at their final path.
    pyproject = (ROOT / "pyproject.toml").as_posix()
    check = [str(ruff), "check", "--fix", "--quiet", "--config", pyproject, "--config"]
    check += ["lint.per-file-ignores = { '*.py' = ['E501'] }"]
    with tempfile.TemporaryDirectory() as work_dir:
        work = Path(work_dir)
        inputs = work / "schemas"
        inputs.mkdir()
        for schema_path, schema in schemas.items():
            flat = inputs / schema_path.name
            flat.write_text(json.dumps(flatten(schema)), encoding="utf-8")
            module = work / python_module_name(schema_path)
            run(
                [
                    sys.executable,
                    "-m",
                    "datamodel_code_generator",
                    "--input",
                    flat.as_posix(),
                    "--input-file-type",
                    "jsonschema",
                    "--output-model-type",
                    "pydantic_v2.BaseModel",
                    "--target-python-version",
                    "3.12",
                    # Format with our own Ruff settings afterwards, so the generated
                    # code passes the same lint and format checks as the rest.
                    "--formatters",
                    "builtin",
                    "--use-schema-description",
                    "--enum-field-as-literal",
                    "all",
                    "--use-double-quotes",
                    "--strict-nullable",
                    "--use-standard-collections",
                    "--use-one-literal-as-default",
                    # `Annotated[int, Field(ge=0)]` instead of `conint(ge=0)`: only
                    # the former is a valid type expression to the type checker.
                    "--use-annotated",
                    "--output",
                    module.as_posix(),
                ]
            )
        for name, text in modules.items():
            (work / name).write_text(text, encoding="utf-8")
        run([*check, work.as_posix()])
        run([str(ruff), "format", "--quiet", "--config", pyproject, work.as_posix()])
        texts = {path.name: path.read_text(encoding="utf-8") for path in work.glob("*.py")}
    for name in texts:
        texts[name] = GENERATED_TIMESTAMP.sub("", texts[name])
    texts["__init__.py"] = PY_HEADER
    return {PY_GENERATED / name: text for name, text in texts.items()}


# --- TypeScript --------------------------------------------------------------------------


def generate_typescript(schemas: Mapping[Path, dict[str, Any]]) -> dict[Path, str]:
    node = executable("node")
    json2ts = node_script("json-schema-to-typescript")
    outputs = {}
    with tempfile.TemporaryDirectory() as work_dir:
        for schema_path, schema in schemas.items():
            flat = Path(work_dir) / schema_path.name
            flat.write_text(json.dumps(flatten(schema)), encoding="utf-8")
            text = run([node, json2ts, flat.as_posix()])
            if not text.lstrip().startswith("/* eslint-disable */"):
                raise ContractError(f"{shown(schema_path)}: unexpected output: {text[:200]}")
            outputs[TS_GENERATED / f"{schema_path.stem}.ts"] = text
    return outputs


def examples_typescript(schemas: Mapping[Path, dict[str, Any]]) -> str:
    """The example documents as constants checked against their contract.

    TypeScript widens the strings of an imported JSON file to `string`, which
    leaves nothing to tell the members of a discriminated union apart. Embedded
    as object literals followed by `as const satisfies`, the literals survive
    and type-checking the frontend checks every example, field by field.
    """
    entries = []
    for path in sorted(EXAMPLE_DIR.glob("*.json")):
        schema_path = schema_of_example(path, schemas)
        if schema_path is None:
            raise ContractError(f"{shown(path)}: there is no schema with this name")
        document = read_json(path)
        base, _, case = path.stem.partition("--")
        words = re.split(r"[.-]", re.sub(r"\.v\d+$", "", base) + f"-{case}")
        identifier = "".join(word.capitalize() for word in words) + "Examples"
        title = schemas[schema_path]["title"]
        target = f"readonly {title}[]" if isinstance(document, list) else title
        entries.append(
            (identifier[0].lower() + identifier[1:], path, document, target, schema_path)
        )

    lines = [
        "/* eslint-disable */",
        "// Generated by contracts/generate.py from contracts/examples/. Do not edit.",
        "",
    ]
    for title, stem in sorted({(schemas[sp]["title"], sp.stem) for *_, sp in entries}):
        lines.append(f'import type {{ {title} }} from "./{stem}";')
    lines.append("")
    for identifier, path, document, target, _ in entries:
        lines += [
            f"/** contracts/examples/{path.name} */",
            f"export const {identifier} = "
            + json.dumps(document, indent=2, ensure_ascii=False)
            + f" as const satisfies {target};",
            "",
        ]
    return "\n".join(lines)


# --- event catalog -----------------------------------------------------------------------


def event_variants(sim_event: dict[str, Any]) -> dict[str, str]:
    """Event type -> name of the definition of the event that carries it."""
    variants = {}
    for name, definition in sim_event["$defs"].items():
        for part in definition.get("allOf", []):
            event_type = part.get("properties", {}).get("type", {})
            if "const" in event_type:
                variants[event_type["const"]] = name
    return variants


def check_catalog(catalog: dict[str, Any], sim_event: dict[str, Any]) -> dict[str, str]:
    """Check the catalog against the schema and return the event variants."""
    definitions = sim_event["$defs"]
    variants = event_variants(sim_event)
    listed = [event["type"] for event in catalog["events"]]
    if len(set(listed)) != len(listed):
        raise ContractError("catalog.v1.json: an event type is listed twice")
    if listed != list(variants):
        raise ContractError(
            "catalog.v1.json: events must be the event variants of sim-event.v1.json,"
            f" in the same order. Only in the catalog: {sorted(set(listed) - set(variants))}."
            f" Only in the schema: {sorted(set(variants) - set(listed))}."
        )
    for event in catalog["events"]:
        used = definitions[variants[event["type"]]]["allOf"][1]["properties"]["payload"]
        if used.get("$ref") != f"#/$defs/{event['payload']}":
            raise ContractError(
                f"catalog.v1.json: {event['type']} names payload {event['payload']},"
                f" but sim-event.v1.json uses {used.get('$ref')}"
            )
    return variants


def catalog_python(catalog: dict[str, Any]) -> str:
    lines = [
        "# generated by contracts/generate.py from contracts/events/catalog.v1.json.",
        "",
        "from collections.abc import Mapping",
        "from typing import NamedTuple",
        "",
        f"EVENT_CATALOG_VERSION = {quoted(catalog['version'])}",
        "EVENT_CATEGORIES: Mapping[str, str] = {",
        *[f"    {quoted(c['key'])}: {quoted(c['label'])}," for c in catalog["categories"]],
        "}",
        "",
        "",
        "class EventTypeInfo(NamedTuple):",
        "    type: str",
        "    category: str",
        "    subject: str",
        "    payload: str",
        "",
        "",
        "EVENT_INFO: Mapping[str, EventTypeInfo] = {",
        *[
            f"    {quoted(e['type'])}: EventTypeInfo("
            f"{quoted(e['type'])}, {quoted(e['category'])}, "
            f"{quoted(e['subject'])}, {quoted(e['payload'])}),"
            for e in catalog["events"]
        ],
        "}",
        "EVENT_TYPES: tuple[str, ...] = (",
        *[f"    {quoted(e['type'])}," for e in catalog["events"]],
        ")",
        "",
    ]
    return "\n".join(lines)


def catalog_typescript(catalog: dict[str, Any]) -> str:
    events = catalog["events"]
    subjects = sorted({event["subject"] for event in events})
    lines = [
        "/* eslint-disable */",
        "// Generated by contracts/generate.py from contracts/events/catalog.v1.json. Do not edit.",
        "",
        f"export const EVENT_CATALOG_VERSION = {quoted(catalog['version'])};",
        "",
        "export const EVENT_CATEGORIES = [",
        *[
            f"  {{ key: {quoted(c['key'])}, label: {quoted(c['label'])} }},"
            for c in catalog["categories"]
        ],
        "] as const;",
        "export const EVENT_SUBJECTS = [",
        *[f"  {quoted(subject)}," for subject in subjects],
        "] as const;",
        "",
        'export type EventCategory = (typeof EVENT_CATEGORIES)[number]["key"];',
        "export type EventSubject = (typeof EVENT_SUBJECTS)[number];",
        "",
        "export interface EventTypeInfo {",
        "  type: string;",
        "  category: EventCategory;",
        "  subject: EventSubject;",
        "  /** Text shown in the interface. */",
        "  label: string;",
        "  /** Name of the definition in sim-event.v1.ts that shapes `payload`. */",
        "  payload: string;",
        "}",
        "",
        "export const EVENT_CATALOG = [",
        *[
            "  {"
            f" type: {quoted(e['type'])}, category: {quoted(e['category'])},"
            f" subject: {quoted(e['subject'])}, label: {quoted(e['label'])},"
            f" payload: {quoted(e['payload'])} "
            "},"
            for e in events
        ],
        "] as const satisfies readonly EventTypeInfo[];",
        "",
        'export type EventType = (typeof EVENT_CATALOG)[number]["type"];',
        "",
        "const BY_TYPE = new Map(EVENT_CATALOG.map((info) => [info.type, info]));",
        "",
        "/** Catalog entry of an event type. */",
        "export function eventInfo<T extends EventType>(type: T): EventTypeInfo & { type: T } {",
        "  return BY_TYPE.get(type) as EventTypeInfo & { type: T };",
        "}",
        "",
    ]
    return "\n".join(lines)


def catalog_markdown(
    catalog: dict[str, Any], sim_event: dict[str, Any], variants: dict[str, str]
) -> str:
    # The document is written in Chinese, so its punctuation is full-width on purpose.
    definitions = sim_event["$defs"]
    labels = {category["key"]: category["label"] for category in catalog["categories"]}
    lines = [
        "# 事件目录 v1",
        "",
        "由 `uv run python contracts/generate.py` 根据 [`catalog.v1.json`](catalog.v1.json)"
        " 和 [`sim-event.v1.json`](../schemas/sim-event.v1.json) 生成，不要手工修改。",  # noqa: RUF001
        "",
        "每条事件都带五个字段：`seq`（运行内从 1 递增的序号）、`t`（仿真时刻，单位是班次分钟）、"  # noqa: RUF001
        " `type`、`entity`（事件主体的标识）和 `payload`。`entity` 是哪一种标识见“主体”列。"  # noqa: RUF001
        "“载荷”列依次列出 `payload` 的必填字段和可选字段，可选的写在括号里。"  # noqa: RUF001
        "“何时产生”是 Schema 里该事件的说明原文。",
        "",
        "| 事件类型 | 类别 | 界面名称 | 主体 | 载荷 | 何时产生 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for event in catalog["events"]:
        payload = definitions[event["payload"]]
        optional = [name for name in payload["properties"] if name not in payload["required"]]
        fields = [f"`{name}`" for name in payload["required"]]
        fields += [f"（`{name}`）" for name in optional]  # noqa: RUF001
        lines.append(
            f"| `{event['type']}` | {labels[event['category']]} | {event['label']} |"
            f" `{event['subject']}` | {' '.join(fields)} |"
            f" {definitions[variants[event['type']]]['description']} |"
        )
    lines.append("")
    return "\n".join(lines)


# --- OpenAPI ------------------------------------------------------------------------------


def openapi_outputs() -> dict[Path, str]:
    from portev.api.app import create_app

    # Fed to the type generator on standard input, so that the types always come
    # from the application as it is now, not from the snapshot on disk.
    text = json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n"
    types = run([executable("node"), node_script("openapi-typescript")], stdin=text)
    return {OPENAPI_JSON: text, TS_GENERATED / "openapi.ts": types}


# --- orchestration -----------------------------------------------------------------------


def contract_outputs() -> dict[Path, str]:
    """What follows from the schemas, the examples and the event catalog alone."""
    schemas = load_schemas()
    validate_examples(schemas)

    catalog = read_json(EVENT_CATALOG)
    problem = first_error(catalog, read_json(EVENT_CATALOG_SCHEMA))
    if problem is not None:
        raise ContractError(f"{shown(EVENT_CATALOG)}: {problem}")
    sim_event = schemas[SCHEMA_DIR / "sim-event.v1.json"]
    variants = check_catalog(catalog, sim_event)

    outputs = generate_python(schemas, {"event_catalog.py": catalog_python(catalog)})
    outputs.update(generate_typescript(schemas))
    outputs[TS_GENERATED / "event-catalog.ts"] = catalog_typescript(catalog)
    outputs[TS_GENERATED / "examples.ts"] = examples_typescript(schemas)
    outputs[EVENT_CATALOG_MD] = catalog_markdown(catalog, sim_event, variants)
    return outputs


def generate() -> dict[Path, str]:
    """Everything that is generated: the contracts, then what the application serves."""
    return {**contract_outputs(), **openapi_outputs()}


def compare(outputs: Mapping[Path, str], *, managed: bool = True) -> list[str]:
    """Describe every difference between `outputs` and the files on disk.

    With `managed`, a file in a generated directory that `outputs` does not hold
    is a difference too.
    """
    problems = []
    for path, text in outputs.items():
        if not path.exists():
            problems.append(f"missing:     {shown(path)}")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"out of date: {shown(path)}")
    if managed:
        held = set(outputs)
        for directory in MANAGED_DIRS:
            for path in directory.rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts and path not in held:
                    problems.append(f"unexpected:  {shown(path)}")
    return problems


def report(problems: list[str]) -> int:
    print("Generated files do not match contracts/:", file=sys.stderr)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    print("\nRun `uv run python contracts/generate.py` and commit the result.", file=sys.stderr)
    return 1


def write(outputs: Mapping[Path, str]) -> int:
    changed = 0
    for path, text in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            changed += 1
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate code from the contracts.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare the generated files with the sources; exit with 1 on a difference",
    )
    args = parser.parse_args(argv)
    try:
        # The models of the contracts come first, and are in place before the
        # application is imported: the application imports them, and a contract
        # may be new. A difference there ends the check, since the OpenAPI
        # document of an application built on other models says nothing.
        outputs = contract_outputs()
        written = 0 if args.check else write(outputs)
        problems = compare(outputs, managed=False)
        if args.check and problems:
            return report(problems)
        from_openapi = openapi_outputs()
        written += 0 if args.check else write(from_openapi)
        total = len(outputs) + len(from_openapi)
        if args.check:
            problems = compare({**outputs, **from_openapi})
            if problems:
                return report(problems)
            print(f"contracts: {total} generated files are up to date.")
            return 0
        print(f"contracts: wrote {written} of {total} generated files.")
        return 0
    except ContractError as error:
        print(f"contracts: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
