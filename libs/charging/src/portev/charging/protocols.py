"""Core protocols and reference adapters for charging optimization plugins."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol, runtime_checkable

from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_problem_v1 import Options

ReservationId = str
SolveOptions = Options


def compute_config_hash(config: Mapping[str, Any] | None) -> str:
    """Return a short deterministic SHA-256 fingerprint for plugin configuration."""
    normalized = json.dumps(dict(config or {}), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class AlgorithmDescriptor:
    """Public metadata describing a registered charging optimizer plugin."""

    name: str
    version: str
    capabilities: tuple[str, ...]
    options_schema: dict[str, Any]


@runtime_checkable
class ChargingOptimizer(Protocol):
    """Protocol implemented by every pluggable charging scheduling optimizer."""

    name: str
    version: str
    capabilities: frozenset[str]
    options_schema: ClassVar[dict[str, Any]]

    def __init__(self, config: dict[str, Any] | None = None) -> None: ...

    def solve(
        self,
        problem: ChargingProblem,
        options: SolveOptions,
        *,
        deadline_ts: float,
    ) -> ChargingPlan: ...


@runtime_checkable
class ProblemSource(Protocol):
    """Builds a self-contained ``ChargingProblem`` from run state at ``at_min``."""

    def build(self, run_id: str, at_min: float) -> ChargingProblem: ...


@runtime_checkable
class PlanSink(Protocol):
    """Submits an accepted ``ChargingPlan`` downstream and returns created reservation IDs."""

    def submit(self, plan: ChargingPlan, run_id: str) -> list[ReservationId]: ...


@dataclass(slots=True)
class StaticProblemSource:
    """Reference ``ProblemSource`` backed by an in-memory map or callable builder."""

    problems: dict[str, ChargingProblem]

    def build(self, run_id: str, at_min: float) -> ChargingProblem:
        if run_id not in self.problems:
            raise KeyError(f"no charging problem registered for run {run_id!r}")
        base = self.problems[run_id]
        if at_min <= base.horizon.start_min:
            return base
        return base.model_copy(
            update={"horizon": base.horizon.model_copy(update={"start_min": at_min})}
        )


@dataclass(slots=True)
class RecordingPlanSink:
    """Reference ``PlanSink`` that assigns deterministic reservation IDs per session."""

    submitted: list[tuple[str, ChargingPlan, list[ReservationId]]] = field(default_factory=list)

    def submit(self, plan: ChargingPlan, run_id: str) -> list[ReservationId]:
        ids = [
            f"RES-{run_id}-{idx + 1:03d}-{session.vehicle_id}"
            for idx, session in enumerate(plan.sessions)
        ]
        self.submitted.append((run_id, plan, ids))
        return ids
