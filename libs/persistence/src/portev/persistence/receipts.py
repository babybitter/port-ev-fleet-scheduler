"""Ledger reads and writes for ``observation_receipt`` rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Connection, insert, select

from portev.persistence.decision import ObservationReceipt

type Row = Mapping[str, Any]


def write_receipts(connection: Connection, run_id: str, records: Sequence[Any]) -> int:
    """Persist one batch of observation receipt records inside the caller's transaction."""
    if not records:
        return 0
    rows: list[dict[str, Any]] = []
    for record in records:
        data = record.model_dump() if hasattr(record, "model_dump") else dict(record)
        rows.append(
            {
                "run_id": run_id,
                "source": data["source"],
                "event_id": data["event_id"],
                "entity_id": data["entity_id"],
                "field": data["field"],
                "outcome": data["outcome"],
                "before_value": data.get("before_value"),
                "after_value": data.get("after_value"),
            }
        )
    connection.execute(insert(ObservationReceipt), rows)
    return len(rows)


def find_by_source_event(
    connection: Connection, run_id: str, source: str, event_id: str
) -> list[dict[str, Any]]:
    """Return observation receipts for ``(run_id, source, event_id)`` in insertion order."""
    found = connection.execute(
        select(ObservationReceipt)
        .where(
            ObservationReceipt.run_id == run_id,
            ObservationReceipt.source == source,
            ObservationReceipt.event_id == event_id,
        )
        .order_by(ObservationReceipt.receipt_id)
    ).mappings()
    return [dict(row) for row in found]


def list_for_run(
    connection: Connection, run_id: str, *, after_receipt_id: int = 0
) -> list[dict[str, Any]]:
    """Return observation receipts recorded for ``run_id`` after ``after_receipt_id``."""
    found = connection.execute(
        select(ObservationReceipt)
        .where(
            ObservationReceipt.run_id == run_id,
            ObservationReceipt.receipt_id > after_receipt_id,
        )
        .order_by(ObservationReceipt.receipt_id)
    ).mappings()
    return [dict(row) for row in found]
