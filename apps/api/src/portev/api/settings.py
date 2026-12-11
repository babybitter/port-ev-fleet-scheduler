"""Runtime configuration, read from environment variables prefixed with ``PORTEV_``."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide settings. The application creates exactly one instance."""

    model_config = SettingsConfigDict(env_prefix="PORTEV_", env_file=".env", extra="ignore")

    # SQLAlchemy URL. The default points at the database started by infra/compose.yaml
    # when only the `db` service is running on the host.
    database_url: str = "postgresql+psycopg://portev:portev@127.0.0.1:5432/portev"
