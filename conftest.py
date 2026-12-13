"""The base every test in the workspace stands on: ``apps/``, ``libs/`` and ``tests/`` alike.

Three things are set up here.

Database tests run against a real PostgreSQL. Every test session gets
databases of its own: each is created empty, migrated by the tests that need
it, and dropped at the end, so nothing a test writes can leak into another run
or into the development database.

The server comes from PORTEV_TEST_DATABASE_URL. When the variable is not set,
the database of the local container stack is used if it is running; otherwise
the database tests are skipped and the skip message says how to enable them. An
address that was given explicitly has to work: then the suite fails instead.

Hypothesis, which tries the invariants on numbers of its own choosing, gets one
profile for the whole workspace.

Last, the scenario data set under docs/ is read once, as it lies, and given to
the domain kernel as entities.
"""

import os
import uuid
from collections.abc import Callable, Iterator

import pytest
from hypothesis import settings
from sqlalchemy import URL, NullPool, create_engine, text
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

from portev.domain import InvariantBroken, Scenario
from portev.persistence import migrate
from portev.persistence.config import DEFAULT_DATABASE_URL
from tests.support.scenarios import SCENARIO_IDS, build_scenario, read_tables

TEST_DATABASE_URL_ENV = "PORTEV_TEST_DATABASE_URL"
SKIP_REASON = (
    "PostgreSQL is not reachable. Set PORTEV_TEST_DATABASE_URL, or start the local"
    " stack with `bash infra/scripts/up.sh`."
)

# No deadline: a slow example, on a loaded machine or under coverage, would fail
# a test for a reason that has nothing to do with the invariant.
#
# Every run loads the `portev` profile. `thorough` looks twenty times harder, for
# before a release; it is named in PORTEV_HYPOTHESIS_PROFILE.
settings.register_profile("portev", max_examples=100, deadline=None)
settings.register_profile("thorough", max_examples=2000, deadline=None)
settings.load_profile(os.environ.get("PORTEV_HYPOTHESIS_PROFILE", "portev"))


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


# --- the scenario data set ------------------------------------------------------------------


@pytest.fixture(scope="session")
def tables() -> dict[str, list[dict[str, str]]]:
    """Every row of the files the kernel has an entity for, and of the reference results."""
    return read_tables()


@pytest.fixture(scope="session")
def scenario_of(tables: dict[str, list[dict[str, str]]]) -> Callable[[str], Scenario]:
    """Build a scenario of the data set as the kernel sees it; each one is built once."""
    built: dict[str, Scenario] = {}

    def make(scenario_id: str) -> Scenario:
        if scenario_id not in built:
            built[scenario_id] = build_scenario(scenario_id, tables)
        return built[scenario_id]

    return make


@pytest.fixture(scope="session")
def scenario_ids() -> list[str]:
    return list(SCENARIO_IDS)


@pytest.fixture
def refuses() -> Callable[[Callable[[], object], str], None]:
    """`refuses(make, rule)`: `make` breaks `rule`, and the kernel says so by its name."""

    def check(make: Callable[[], object], rule: str) -> None:
        with pytest.raises(InvariantBroken) as caught:
            make()
        assert caught.value.rule == rule
        assert caught.value.entity in str(caught.value)

    return check
