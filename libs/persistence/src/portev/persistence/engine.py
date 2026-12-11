"""Engine factory and connectivity probe shared by the API and the command-line tools."""

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

# Seconds to wait for a TCP connection. Readiness probes must fail fast while the
# database container is still starting.
CONNECT_TIMEOUT_S = 3


def create_db_engine(database_url: str) -> Engine:
    """Create an engine that survives database restarts (it pings connections on checkout)."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_S},
    )


def check_database(engine: Engine) -> None:
    """Raise if a trivial round trip to the database fails."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
