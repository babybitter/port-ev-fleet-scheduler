"""Charging optimizer plugins, registry, protocols, validator, and conformance suite."""

from portev.charging.conformance import assert_optimizer_conformance, conformance_scenarios
from portev.charging.errors import (
    ChargingError,
    DuplicateAlgorithmError,
    InvalidPluginOptionsError,
    PlanValidationError,
    UnknownAlgorithmError,
)
from portev.charging.heuristic import HeuristicChargingOptimizer
from portev.charging.metrics import build_station_load, compute_plan_metrics
from portev.charging.milp_pulp import MilpPulpChargingOptimizer, OrtoolsLinearSolver
from portev.charging.protocols import (
    AlgorithmDescriptor,
    ChargingOptimizer,
    PlanSink,
    ProblemSource,
    RecordingPlanSink,
    ReservationId,
    SolveOptions,
    StaticProblemSource,
    compute_config_hash,
)
from portev.charging.registry import (
    DEFAULT_FALLBACK_CHAIN,
    ENTRY_POINT_GROUP,
    OPTIMIZERS,
    ChargingRegistry,
    create,
    list_algorithms,
    register,
    solve_with_fallback,
)
from portev.charging.validator import ValidationResult, validate_plan

# Explicit registration of built-in charging optimizer plugins.
register(HeuristicChargingOptimizer)
register(MilpPulpChargingOptimizer)

__all__ = [
    "DEFAULT_FALLBACK_CHAIN",
    "ENTRY_POINT_GROUP",
    "OPTIMIZERS",
    "AlgorithmDescriptor",
    "ChargingError",
    "ChargingOptimizer",
    "ChargingRegistry",
    "DuplicateAlgorithmError",
    "HeuristicChargingOptimizer",
    "InvalidPluginOptionsError",
    "MilpPulpChargingOptimizer",
    "OrtoolsLinearSolver",
    "PlanSink",
    "PlanValidationError",
    "ProblemSource",
    "RecordingPlanSink",
    "ReservationId",
    "SolveOptions",
    "StaticProblemSource",
    "UnknownAlgorithmError",
    "ValidationResult",
    "assert_optimizer_conformance",
    "build_station_load",
    "compute_config_hash",
    "compute_plan_metrics",
    "conformance_scenarios",
    "create",
    "list_algorithms",
    "register",
    "solve_with_fallback",
    "validate_plan",
]
