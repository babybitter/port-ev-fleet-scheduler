"""Where the database is when nothing else is configured."""

import os

# The service of infra/compose.yaml. The API and the migrations both read the
# environment variable first, so a deployment never depends on this default.
DATABASE_URL_ENV = "PORTEV_DATABASE_URL"
DEFAULT_DATABASE_URL = "postgresql+psycopg://portev:portev@127.0.0.1:5432/portev"


def database_url() -> str:
    """Address of the database, from the environment or the default."""
    return os.environ.get(DATABASE_URL_ENV, DEFAULT_DATABASE_URL)
