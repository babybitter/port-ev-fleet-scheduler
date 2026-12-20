"""Plugin registry, JSON Schema option validation, entry points, and fallback runner."""

from __future__ import annotations

import importlib.metadata
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import jsonschema

from portev.charging.errors import (
    DuplicateAlgorithmError,
    InvalidPluginOptionsError,
    UnknownAlgorithmError,
)
from portev.charging.protocols import (
    AlgorithmDescriptor,
    ChargingOptimizer,
    SolveOptions,
    compute_config_hash,
)
from portev.charging.validator import validate_plan
from portev.contracts import ChargingPlan, ChargingProblem
from portev.contracts.generated.charging_plan_v1 import Algorithm, Metrics, Rejection

ENTRY_POINT_GROUP = "portev.charging_optimizers"
DEFAULT_FALLBACK_CHAIN: tuple[str, ...] = ("milp_pulp", "cpsat", "heuristic")


def _validate_plugin_config(cls: type[ChargingOptimizer], config: Mapping[str, Any]) -> None:
    schema = getattr(cls, "options_schema", {"type": "object", "additionalProperties": False})
    try:
        jsonschema.validate(instance=dict(config), schema=schema)
    except jsonschema.ValidationError as exc:
        raise InvalidPluginOptionsError(
            f"invalid options for charging optimizer {cls.name!r}: {exc.message}"
        ) from exc


class ChargingRegistry:
    """Explicit registry + factory + entry-point loader for ``ChargingOptimizer`` plugins."""

    def __init__(self, *, discover_entry_points: bool = True) -> None:
        self._plugins: dict[str, type[ChargingOptimizer]] = {}
        self._discover_entry_points = discover_entry_points

    def register(self, cls: type[ChargingOptimizer]) -> type[ChargingOptimizer]:
        """Register ``cls`` under ``cls.name``, refusing blank or duplicate names."""
        name = getattr(cls, "name", "")
        if not name:
            raise ValueError("charging optimizer plugin must define a non-empty 'name'")
        if name in self._plugins:
            raise DuplicateAlgorithmError(f"charging optimizer {name!r} is already registered")
        self._plugins[name] = cls
        return cls

    def register_as(
        self, name: str | None = None
    ) -> Callable[[type[ChargingOptimizer]], type[ChargingOptimizer]]:
        """Decorator form registering an optimizer class (optionally validating ``name``)."""

        def _decorator(cls: type[ChargingOptimizer]) -> type[ChargingOptimizer]:
            if name is not None and cls.name != name:
                raise ValueError(
                    f"charging optimizer class name {cls.name!r} does not match {name!r}"
                )
            return self.register(cls)

        return _decorator

    def _load_entry_point(self, name: str) -> type[ChargingOptimizer] | None:
        if not self._discover_entry_points:
            return None
        eps = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
        for ep in eps:
            if ep.name == name:
                loaded = ep.load()
                if not isinstance(loaded, type):
                    raise TypeError(
                        f"entry point {name!r} in {ENTRY_POINT_GROUP!r} did not resolve to a class"
                    )
                self._plugins[name] = loaded
                return loaded
        return None

    def resolve_class(
        self,
        name: str,
        *,
        fallback_chain: Iterable[str] = DEFAULT_FALLBACK_CHAIN,
    ) -> type[ChargingOptimizer]:
        """Look up optimizer class by name (resolving ``auto`` along ``fallback_chain``)."""
        if name == "auto":
            for candidate in fallback_chain:
                if candidate in self._plugins:
                    return self._plugins[candidate]
                loaded = self._load_entry_point(candidate)
                if loaded is not None:
                    return loaded
            raise UnknownAlgorithmError("auto", self.names())

        cls = self._plugins.get(name) or self._load_entry_point(name)
        if cls is None:
            raise UnknownAlgorithmError(name, self.names())
        return cls

    def names(self) -> tuple[str, ...]:
        """Return sorted names of all currently registered optimizer plugins."""
        return tuple(sorted(self._plugins))

    def describe(self) -> list[AlgorithmDescriptor]:
        """Return public descriptors (name, version, capabilities, schema) for plugins."""
        return [
            AlgorithmDescriptor(
                name=cls.name,
                version=cls.version,
                capabilities=tuple(sorted(cls.capabilities)),
                options_schema=dict(cls.options_schema),
            )
            for _, cls in sorted(self._plugins.items())
        ]

    def create(
        self,
        name: str,
        config: Mapping[str, Any] | None = None,
        *,
        fallback_chain: Iterable[str] = DEFAULT_FALLBACK_CHAIN,
    ) -> ChargingOptimizer:
        """Instantiate an optimizer after validating ``config`` against ``options_schema``."""
        cls = self.resolve_class(name, fallback_chain=fallback_chain)
        cfg = dict(config or {})
        _validate_plugin_config(cls, cfg)
        return cls(cfg)


OPTIMIZERS = ChargingRegistry(discover_entry_points=True)
"""Process-wide charging optimizer registry."""


def register(cls: type[ChargingOptimizer]) -> type[ChargingOptimizer]:
    """Register ``cls`` on the global :data:`OPTIMIZERS` registry."""
    return OPTIMIZERS.register(cls)


def create(
    name: str,
    config: Mapping[str, Any] | None = None,
    *,
    fallback_chain: Iterable[str] = DEFAULT_FALLBACK_CHAIN,
) -> ChargingOptimizer:
    """Instantiate an optimizer from the global :data:`OPTIMIZERS` registry."""
    return OPTIMIZERS.create(name, config, fallback_chain=fallback_chain)


def list_algorithms() -> list[AlgorithmDescriptor]:
    """List metadata for all globally registered charging optimizer plugins."""
    return OPTIMIZERS.describe()


def solve_with_fallback(
    problem: ChargingProblem,
    *,
    algorithm: str | None = None,
    config: Mapping[str, Any] | None = None,
    deadline_ts: float | None = None,
    registry: ChargingRegistry = OPTIMIZERS,
    fallback_chain: tuple[str, ...] = DEFAULT_FALLBACK_CHAIN,
) -> ChargingPlan:
    """Solve ``problem`` via ``algorithm`` and fall back along ``fallback_chain`` on failure."""
    requested = algorithm or problem.options.algorithm
    effective_config = dict(
        config if config is not None else (problem.options.plugin_options or {})
    )
    budget_s = float(problem.options.time_limit_ms) / 1000.0
    deadline = deadline_ts if deadline_ts is not None else (time.perf_counter() + budget_s)

    if requested == "auto":
        chain = [name for name in fallback_chain if name in registry.names()]
        if not chain:
            raise UnknownAlgorithmError("auto", registry.names())
    else:
        tail = [name for name in fallback_chain if name != requested and name in registry.names()]
        chain = [requested, *tail]

    primary = chain[0]
    warnings: list[str] = []
    last_plan: ChargingPlan | None = None
    solver_error = False
    started_before_deadline = time.perf_counter() < deadline

    for idx, algo_name in enumerate(chain):
        now = time.perf_counter()
        remaining = deadline - now
        if remaining <= 0.0:
            if idx == 0 or not started_before_deadline:
                break
            if algo_name != "heuristic":
                continue
            # Keep deterministic fast heuristic viable when an upstream solver overran under load.
            stage_deadline = now + 1.0
        else:
            tail = chain[idx + 1 :]
            if not tail:
                stage_deadline = deadline
            elif tail == ["heuristic"]:
                reserve = min(0.10, remaining * 0.15)
                stage_deadline = now + max(0.01, remaining - reserve)
            else:
                stage_deadline = now + max(0.05, remaining * 0.60)

        opt = registry.create(
            algo_name,
            effective_config if algo_name == primary else {},
            fallback_chain=fallback_chain,
        )
        try:
            plan = opt.solve(problem, problem.options, deadline_ts=stage_deadline)
        except Exception as exc:
            solver_error = True
            warnings.append(f"{algo_name} raised {type(exc).__name__}: {exc}")
            continue

        validation = validate_plan(problem, plan)
        if plan.status in {"optimal", "feasible", "fallback"} and validation.valid:
            if idx > 0:
                merged_warnings = [*warnings, *(plan.warnings or [])]
                return plan.model_copy(
                    update={
                        "status": "fallback",
                        "algorithm": plan.algorithm.model_copy(update={"fallback_from": primary}),
                        "warnings": merged_warnings,
                    }
                )
            return plan

        reason = (
            f"status={plan.status}"
            if validation.valid
            else f"validation failed: {validation.violations[0]}"
        )
        warnings.append(f"{algo_name} failed ({reason})")
        if validation.valid:
            last_plan = plan
        else:
            solver_error = True

    if last_plan is not None:
        merged_warnings = [*warnings, *(last_plan.warnings or [])]
        update: dict[str, Any] = {"warnings": merged_warnings}
        if last_plan.algorithm.name != primary:
            update["algorithm"] = last_plan.algorithm.model_copy(update={"fallback_from": primary})
        return last_plan.model_copy(update=update)

    return ChargingPlan(
        request_id=problem.request_id,
        status="error" if solver_error else "timeout",
        algorithm=Algorithm(
            name=primary,
            version="0.0.0",
            config_hash=compute_config_hash(effective_config),
            fallback_from=None,
        ),
        solver=None,
        sessions=[],
        rejected=[]
        if solver_error
        else [Rejection(vehicle_id=v.vehicle_id, reason="timeout") for v in problem.vehicles],
        station_load=[],
        metrics=Metrics(
            total_energy_kwh=0.0,
            energy_cost=0.0,
            peak_power_kw=0.0,
            total_wait_min=0.0,
            reserve_violations=0,
        ),
        warnings=warnings or ["charging deadline exceeded before a valid plan was found"],
    )


def resolve_options(options: SolveOptions) -> dict[str, Any]:
    """Extract normalized plugin options mapping from ``SolveOptions``."""
    return dict(options.plugin_options or {})
