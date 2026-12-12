"""Apply the migrations to a database.

    uv run python -m portev.persistence upgrade            bring it to the latest revision
    uv run python -m portev.persistence downgrade base     undo every migration
    uv run python -m portev.persistence current            print the revision it is at

`upgrade` and `downgrade` also take a revision. The address of the database
comes from PORTEV_DATABASE_URL, or from the default of the local container stack.
"""

import argparse

from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from portev.persistence import migrate
from portev.persistence.config import database_url
from portev.persistence.engine import create_db_engine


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply the database migrations.")
    parser.add_argument(
        "command", choices=("upgrade", "downgrade", "current"), nargs="?", default="upgrade"
    )
    parser.add_argument(
        "target", nargs="?", help="revision to reach; head for upgrade, base for downgrade"
    )
    args = parser.parse_args(argv)
    engine = create_db_engine(database_url())
    try:
        if args.command == "upgrade":
            migrate.upgrade(engine, args.target or "head")
            print(f"[migrate] {engine.url.database} is at {migrate.head()}")
        elif args.command == "downgrade":
            migrate.downgrade(engine, args.target or "base")
            print(f"[migrate] {engine.url.database} was taken back to {args.target or 'base'}")
        else:
            print(current_revision(engine))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
