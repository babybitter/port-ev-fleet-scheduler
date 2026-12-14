"""Charging optimizer plugins, registry, protocols, validator, and conformance suite."""

from portev.charging.benchmark import (
    DEFAULT_SCALE_POINTS,
    BenchmarkRow,
    ScalePoint,
    format_benchmark_markdown,
    make_synthetic_problem,
    run_scale_benchmark,
)
from portev.charging.conformance import assert_optimizer_conformance, conformance_scenarios
from portev.charging.cpsat import CpsatChargingOptimizer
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
register(CpsatChargingOptimizer)

__all__ = [
    "DEFAULT_FALLBACK_CHAIN",
    "DEFAULT_SCALE_POINTS",
    "ENTRY_POINT_GROUP",
    "OPTIMIZERS",
    "AlgorithmDescriptor",
    "BenchmarkRow",
    "ChargingError",
    "ChargingOptimizer",
    "ChargingRegistry",
    "CpsatChargingOptimizer",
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
    "ScalePoint",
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
    "format_benchmark_markdown",
    "list_algorithms",
    "make_synthetic_problem",
    "register",
    "run_scale_benchmark",
    "solve_with_fallback",
    "validate_plan",
]
