"""Runtime configuration, read from environment variables prefixed with ``PORTEV_``."""

from pydantic_settings import BaseSettings, SettingsConfigDict

from portev.persistence.config import DEFAULT_DATABASE_URL


class Settings(BaseSettings):
    """Process-wide settings. The application creates exactly one instance."""

    model_config = SettingsConfigDict(env_prefix="PORTEV_", env_file=".env", extra="ignore")

    # SQLAlchemy URL. One default is shared with the migrations, so that the API
    # and `python -m portev.persistence` always look at the same database.
    database_url: str = DEFAULT_DATABASE_URL
