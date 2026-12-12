"""Declarative base shared by every model of the persistence package."""

from typing import Any

from sqlalchemy import MetaData
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase

# Constraint names are built from the table and the columns, so that a
# constraint is called the same on every database and an error message names
# it. CHECK constraints carry a name of their own that says what they guard,
# for example ck_task_time_window.
NAMING_CONVENTION: dict[Any, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
    # SQLAlchemy has no token for an exclusion constraint: its class is the key.
    ExcludeConstraint: "ex_%(table_name)s_%(constraint_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
