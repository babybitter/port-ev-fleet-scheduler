"""Fixtures shared by the whole test suite.

Database tests run against a real PostgreSQL. Every test session gets a database
of its own: it is created empty, migrated by the tests that need it, and dropped
at the end, so nothing a test writes can leak into another run or into the
development database.

The server comes from PORTEV_TEST_DATABASE_URL. When the variable is not set,
the database of the local container stack is used if it is running; otherwise
the database tests are skipped and the skip message says how to enable them. An
address that was given explicitly has to work: then the suite fails instead.
"""

import os
import uuid
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import URL, NullPool, create_engine, text
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

from portev.persistence import migrate
from portev.persistence.config import DEFAULT_DATABASE_URL

TEST_DATABASE_URL_ENV = "PORTEV_TEST_DATABASE_URL"
SKIP_REASON = (
    "PostgreSQL is not reachable. Set PORTEV_TEST_DATABASE_URL, or start the local"
    " stack with `bash infra/scripts/up.sh`."
)


def server_url() -> URL:
    """Address of the PostgreSQL server the test databases are created on."""
    url = make_url(os.environ.get(TEST_DATABASE_URL_ENV) or DEFAULT_DATABASE_URL)
    # The project uses psycopg 3 only, so an address that names no driver gets it.
    return url.set(drivername="postgresql+psycopg")


def administrative(url: URL) -> Engine:
    return create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 3})


def require_server(url: URL) -> None:
    try:
        with administrative(url).connect():
            pass
    except (OSError, SQLAlchemyError) as error:
        if os.environ.get(TEST_DATABASE_URL_ENV):
            shown = url.render_as_string(hide_password=True)
            raise RuntimeError(f"PostgreSQL is not reachable at {shown}") from error
        pytest.skip(f"{SKIP_REASON} ({error})")


@pytest.fixture(scope="session")
def new_database() -> Iterator[Callable[[], URL]]:
    """Create databases on the test server, one per call, all dropped at the end."""
    server = server_url()
    require_server(server)
    created: list[str] = []

    def create() -> URL:
        name = f"portev_test_{uuid.uuid4().hex[:12]}"
        with administrative(server).connect() as connection:
            connection.execution_options(isolation_level="AUTOCOMMIT")
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        created.append(name)
        return server.set(database=name)

    yield create

    with administrative(server).connect() as connection:
        connection.execution_options(isolation_level="AUTOCOMMIT")
        for name in created:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def database_url(new_database: Callable[[], URL]) -> URL:
    """A new, empty database that lives as long as the test session."""
    return new_database()


@pytest.fixture(scope="session")
def schema(database_url: URL) -> Iterator[Engine]:
    """An engine on the session database, migrated to the latest revision."""
    engine = create_engine(database_url)
    migrate.upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db(schema: Engine) -> Iterator[Connection]:
    """A connection with an open transaction, undone when the test ends."""
    with schema.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()
