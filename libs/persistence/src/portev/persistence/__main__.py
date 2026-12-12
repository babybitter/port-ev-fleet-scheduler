"""Apply the migrations to a database, and write a data pack into it.

    uv run python -m portev.persistence upgrade            bring it to the latest revision
    uv run python -m portev.persistence downgrade base     undo every migration
    uv run python -m portev.persistence current            print the revision it is at
    uv run python -m portev.persistence import             write a data pack into the database
    uv run python -m portev.persistence verify             compare the database with a data pack

`import` and `verify` take the directory of a data pack; without one, the
scenario data set under docs/ is used. The address of the database comes from
PORTEV_DATABASE_URL, or from the default of the local container stack.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError

from portev.persistence import migrate
from portev.persistence.config import database_url
from portev.persistence.engine import create_db_engine
from portev.persistence.pack import (
    DataPack,
    Issue,
    Mismatch,
    PackConflict,
    PackError,
    load_pack,
    pack_hash,
    read_pack,
    validate_pack,
    verify_pack,
)

DEFAULT_PACK = Path("docs") / "数据集"
SHOWN = 20
UPGRADE = "uv run python -m portev.persistence upgrade"


def current_revision(engine: Engine) -> str:
    """The revision recorded in the database; `base` when none is."""
    with engine.connect() as connection:
        try:
            revisions = (
                connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            )
        except ProgrammingError:
            return "base"
    return ", ".join(revisions) if revisions else "base"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apply the migrations of the database, and write a data pack into it."
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    for name, help_text in (
        ("upgrade", "bring the database to a revision, the latest by default"),
        ("downgrade", "take the database back to a revision; base undoes every migration"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("target", nargs="?", help="revision to reach; head or base")
    commands.add_parser("current", help="print the revision the database is at")
    for name, help_text in (
        ("import", "check a data pack and write it into the database"),
        ("verify", "compare the database with a data pack, field by field"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "pack", nargs="?", type=Path, default=DEFAULT_PACK, help="directory of the data pack"
        )
        if name == "import":
            command.add_argument(
                "--check", action="store_true", help="check the pack against its rules only"
            )
            command.add_argument(
                "--replace",
                action="store_true",
                help="also write over scenarios that are in the database "
                "but did not come from a pack",
            )
        else:
            command.add_argument(
                "--sample",
                type=int,
                metavar="N",
                help="compare N rows spread over the tables instead of every row",
            )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    engine = create_db_engine(database_url())
    try:
        if args.command in ("import", "verify"):
            return _pack_command(engine, args)
        try:
            if args.command == "upgrade":
                migrate.upgrade(engine, args.target or "head")
                print(f"[migrate] {engine.url.database} is at {migrate.head()}")
            elif args.command == "downgrade":
                migrate.downgrade(engine, args.target or "base")
                print(f"[migrate] {engine.url.database} was taken back to {args.target or 'base'}")
            else:
                print(current_revision(engine))
        except OperationalError as error:
            print(f"[migrate] cannot reach the database: {error.orig}")
            return 1
    finally:
        engine.dispose()
    return 0


def _pack_command(engine: Engine, args: argparse.Namespace) -> int:
    name: str = args.command
    tag = f"[{name}]"
    try:
        pack = read_pack(args.pack)
    except PackError as error:
        print(f"{tag} not a data pack: {error}")
        return 1
    master = pack.master_rows
    total = sum(len(table.cells) for table in pack.files.values())
    print(f"{tag} pack {pack.directory}: {total:,} rows in {len(pack.files)} files")
    others = total - master
    if others:
        print(f"{tag} {master:,} of them are master data and {others:,} are reference results")
    else:
        print(f"{tag} all of them are master data")

    issues = validate_pack(pack)
    if issues:
        _show(tag, issues)
        print(f"{tag} {len(issues)} problems; nothing was written")
        return 1
    print(f"{tag} sha256 {pack_hash(pack)}")
    if getattr(args, "check", False):
        print(f"{tag} no problems in {total:,} rows; nothing was written")
        return 0

    try:
        revision = current_revision(engine)
        if revision != migrate.head():
            print(f"{tag} the database is at {revision}; run `{UPGRADE}` first")
            return 1
        if name == "import":
            return _import(engine, pack, tag, replace=args.replace)
        return _verify(engine, pack, tag, total, sample=args.sample)
    except OperationalError as error:
        print(f"{tag} cannot reach the database: {error.orig}")
        return 1


def _import(engine: Engine, pack: DataPack, tag: str, *, replace: bool) -> int:
    try:
        with engine.begin() as connection:
            result = load_pack(connection, pack, replace=replace)
    except PackConflict as error:
        print(f"{tag} nothing was written. In the database, and not imported from a pack:")
        print(f"{tag}   {', '.join(error.scenario_ids)}")
        print(f"{tag} run again with --replace to write over them")
        return 1
    except IntegrityError as error:
        print(f"{tag} nothing was written; a row breaks a constraint of the tables:")
        print(f"{tag}   {_constraint(error)}")
        return 1
    print(
        f"{tag} {result.rows:,} rows written: {result.scenarios} scenarios, "
        f"{result.tables} tables, {result.runs} reference runs, "
        f"{result.stations} charging stations derived"
    )
    for file, table in pack.other_files.items():
        print(f"{tag} not written, fills no table: {file} with {len(table.cells):,} rows")
    return 0


def _verify(engine: Engine, pack: DataPack, tag: str, rows: int, *, sample: int | None) -> int:
    with engine.connect() as connection:
        result = verify_pack(connection, pack, sample=sample)
    if result.mismatches:
        _show(tag, result.mismatches)
        print(
            f"{tag} {len(result.mismatches)} difference{'s' if len(result.mismatches) > 1 else ''} "
            f"in {result.compared:,} rows compared with {pack.directory}"
        )
        return 1
    derived = f"{result.runs} reference runs and {result.stations} charging stations"
    if sample is None:
        print(
            f"{tag} {result.compared:,} rows from the files, {derived} compared with the "
            "database, field by field: all match"
        )
    else:
        print(
            f"{tag} {result.compared} of {rows:,} rows compared, evenly spread over the tables, "
            f"and {derived}: all match the database"
        )
    return 0


def _show(tag: str, items: Sequence[Issue | Mismatch]) -> None:
    for item in items[:SHOWN]:
        print(f"{tag}   {item}")
    if len(items) > SHOWN:
        print(f"{tag}   ... and {len(items) - SHOWN} more")


def _constraint(error: IntegrityError) -> str:
    """The constraint a row broke and the row, as PostgreSQL reports them."""
    diagnostic = getattr(error.orig, "diag", None)
    name = getattr(diagnostic, "constraint_name", None)
    detail = getattr(diagnostic, "message_detail", None)
    return ": ".join(part for part in (name, detail) if part) or str(error.orig)


if __name__ == "__main__":
    raise SystemExit(main())
