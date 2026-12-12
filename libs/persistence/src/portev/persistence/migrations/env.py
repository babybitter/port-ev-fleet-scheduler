"""Alembic environment.

The address of the database comes from PORTEV_DATABASE_URL, or from the default
of the local container stack. A caller that already holds a connection passes it
in ``config.attributes["connection"]`` and keeps the transaction to itself: the
migration runner in portev.persistence.migrate does this, so that one command is
one transaction.
"""

from alembic import context
from sqlalchemy import Connection, create_engine, pool

# Importing the models is what registers the tables on the metadata.
import portev.persistence.models  # noqa: F401
from portev.persistence.base import Base
from portev.persistence.config import database_url

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL for the migrations instead of running them against a database."""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    given: Connection | None = config.attributes.get("connection")
    if given is not None:
        run_migrations(given)
        return
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            run_migrations(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
