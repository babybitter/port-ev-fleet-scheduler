"""Read queries for run event logs, snapshots, and WebSocket catchup/streaming.

All event-stream and replay queries live here so the WebSocket hub and the
REST replay routes read the same committed shape from PostgreSQL.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, select

from portev.persistence.runtime import SimEvent, SimRun, SimSnapshot

OUTCOME_OF_STATUS = {
    "finished": "completed",
    "cancelled": "cancelled",
    "failed": "failed",
}


def run_stats(connection: Connection, run_id: str) -> dict[str, Any] | None:
    """Lightweight run summary matching ``StatsFrame`` without its ``type`` discriminator."""
    row = (
        connection.execute(
            select(
                SimRun.run_id,
                SimRun.status,
                SimRun.sim_time_min,
                SimRun.last_event_seq,
                SimRun.running,
                SimRun.revision,
            ).where(SimRun.run_id == run_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return {
        "run_id": row["run_id"],
        "status": row["status"],
        "outcome": OUTCOME_OF_STATUS.get(row["status"]),
        "sim_time_min": row["sim_time_min"],
        "last_seq": row["last_event_seq"],
        "running": row["running"],
        "revision": row["revision"],
    }


def events_after(
    connection: Connection,
    run_id: str,
    after_seq: int = 0,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return ordered event envelopes for ``run_id`` with ``seq > after_seq``."""
    stmt = (
        select(
            SimEvent.seq,
            SimEvent.sim_time_min,
            SimEvent.type,
            SimEvent.entity_id,
            SimEvent.payload,
        )
        .where(SimEvent.run_id == run_id, SimEvent.seq > after_seq)
        .order_by(SimEvent.seq)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return [
        {
            "seq": row["seq"],
            "t": row["sim_time_min"],
            "type": row["type"],
            "entity": row["entity_id"],
            "payload": row["payload"],
        }
        for row in connection.execute(stmt).mappings()
    ]


def snapshot_at(
    connection: Connection,
    run_id: str,
    *,
    at_min: float | None = None,
    snapshot_seq: int | None = None,
) -> dict[str, Any] | None:
    """Return a snapshot matching ``snapshot.v1.json`` for replay or WS catchup.

    When ``snapshot_seq`` is given, returns that exact snapshot; when ``at_min``
    is given, returns the latest snapshot not after ``at_min``; otherwise returns
    the latest snapshot of ``run_id``.
    """
    stmt = select(
        SimSnapshot.run_id,
        SimSnapshot.snapshot_seq,
        SimSnapshot.sim_time_min,
        SimSnapshot.last_event_seq,
        SimSnapshot.state,
    ).where(SimSnapshot.run_id == run_id)
    if snapshot_seq is not None:
        stmt = stmt.where(SimSnapshot.snapshot_seq == snapshot_seq)
    elif at_min is not None:
        stmt = stmt.where(SimSnapshot.sim_time_min <= at_min).order_by(
            SimSnapshot.snapshot_seq.desc()
        )
    else:
        stmt = stmt.order_by(SimSnapshot.snapshot_seq.desc())

    row = connection.execute(stmt.limit(1)).mappings().first()
    if row is None:
        return None
    return {
        "run_id": row["run_id"],
        "snapshot_seq": row["snapshot_seq"],
        "sim_time_min": row["sim_time_min"],
        "last_event_seq": row["last_event_seq"],
        "state": row["state"],
    }
