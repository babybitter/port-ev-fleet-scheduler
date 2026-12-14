"""Persistence helpers for registering and querying trained RL model checkpoints."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Connection, select
from sqlalchemy.dialects.postgresql import insert as upsert

from portev.persistence.evaluation import RlModel


def register_rl_model(
    connection: Connection,
    *,
    model_id: str,
    algorithm: str,
    weights_path: str,
    weights_hash: str,
    obs_schema_version: str,
    train_run_ref: str | None = None,
    metrics: Mapping[str, Any] | None = None,
) -> str:
    """Insert or update an RL checkpoint record in the ``rl_model`` table."""
    if not model_id.strip():
        raise ValueError("model_id must not be blank")
    if len(weights_hash) != 64:
        raise ValueError("weights_hash must be a 64-character SHA-256 hex digest")
    stmt = (
        upsert(RlModel)
        .values(
            model_id=model_id.strip(),
            algorithm=algorithm.strip(),
            train_run_ref=train_run_ref,
            weights_path=weights_path,
            weights_hash=weights_hash.lower(),
            obs_schema_version=obs_schema_version,
            metrics=dict(metrics) if metrics is not None else None,
        )
        .on_conflict_do_update(
            index_elements=[RlModel.model_id],
            set_={
                "algorithm": algorithm.strip(),
                "train_run_ref": train_run_ref,
                "weights_path": weights_path,
                "weights_hash": weights_hash.lower(),
                "obs_schema_version": obs_schema_version,
                "metrics": dict(metrics) if metrics is not None else None,
            },
        )
    )
    connection.execute(stmt)
    return model_id.strip()


def get_rl_model(connection: Connection, model_id: str) -> dict[str, Any] | None:
    """Fetch one registered RL model record by ``model_id``."""
    row = (
        connection.execute(select(RlModel).where(RlModel.model_id == model_id))
        .mappings()
        .one_or_none()
    )
    return dict(row) if row is not None else None


def list_rl_models(connection: Connection) -> Sequence[dict[str, Any]]:
    """Return all registered RL models ordered by ``model_id``."""
    rows = connection.execute(select(RlModel).order_by(RlModel.model_id.asc())).mappings().all()
    return [dict(row) for row in rows]
