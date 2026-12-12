"""Run the migrations from code.

Tests, the API start-up and the command-line tools all come through here, so
none of them needs to know where the migration scripts live. One command is one
transaction: PostgreSQL can roll back DDL, so a migration that fails halfway
leaves the database as it was.
"""

from collections.abc import Callable
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def alembic_config() -> Config:
    """An Alembic configuration that reads no .ini file."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS.as_posix())
    return config


def _run(action: Callable[[Config, str], None], engine: Engine, target: str) -> None:
    with engine.begin() as connection:
        config = alembic_config()
        config.attributes["connection"] = connection
        action(config, target)


def upgrade(engine: Engine, target: str = "head") -> None:
    """Bring the database behind `engine` to `target`; by default to the latest revision."""
    _run(command.upgrade, engine, target)


def downgrade(engine: Engine, target: str) -> None:
    """Take the database behind `engine` back to `target`; `base` undoes every migration."""
    _run(command.downgrade, engine, target)


def head() -> str:
    """The latest revision, or an empty string when there is none."""
    return ScriptDirectory.from_config(alembic_config()).get_current_head() or ""
