"""Earliest-Deadline-First (EDF) example charging optimizer plugin."""

from __future__ import annotations

import time
from typing import Any, ClassVar

from portev.charging.heuristic import HeuristicChargingOptimizer
from portev.charging.protocols import SolveOptions
from portev.contracts import ChargingPlan, ChargingProblem


class EarliestDeadlineFirstOptimizer(HeuristicChargingOptimizer):
    """Schedules charging sessions ordered by earliest vehicle ``need_by_min``."""

    name = "example_edf"
    version = "1.0.0"
    capabilities = frozenset(
        {
            "earliest_available",
            "edf_priority",
            "site_power_limit",
            "outages",
            "bookings",
            "base_load",
            "reserve_safety",
        }
    )
    options_schema: ClassVar[dict[str, Any]] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "respect_need_by": {"type": "boolean", "default": True},
            "allow_throttled_rate": {"type": "boolean", "default": True},
        },
    }

    def solve(
        self,
        problem: ChargingProblem,
        options: SolveOptions,
        *,
        deadline_ts: float,
    ) -> ChargingPlan:
        """Prioritize urgent vehicles by ``need_by_min`` before delegating to safe allocator."""
        if time.perf_counter() >= deadline_ts:
            return super().solve(problem, options, deadline_ts=deadline_ts)
        ordered_vehicles = sorted(
            problem.vehicles,
            key=lambda v: (
                float(v.need_by_min) if v.need_by_min is not None else float("inf"),
                float(v.free_from_min),
                v.vehicle_id,
            ),
        )
        reordered = problem.model_copy(update={"vehicles": ordered_vehicles})
        return super().solve(reordered, options, deadline_ts=deadline_ts)
