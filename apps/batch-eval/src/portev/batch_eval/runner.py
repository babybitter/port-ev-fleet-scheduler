"""Multiprocess and sequential batch runner for ``scenario x policy x seed`` trials."""

from __future__ import annotations

import json
import multiprocessing
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

# Register optimizer-backed rolling policies; lazy RL proxy is optional when torch/rl is omitted.
import portev.charging.policies as _charging_policies  # noqa: F401

try:
    import portev.rl.lazy as _rl_lazy
except ModuleNotFoundError:
    _rl_lazy = None  # type: ignore[assignment]
from portev.dispatch import Dispatcher, make
from portev.eval.summary import evaluate
from portev.sim import Action, DecisionContext, FleetWorld, Observation, SimEngine, SimScenario
from portev.sim import load_scenario as parse_sim_scenario

_WORKER_SCENARIOS: dict[str, SimScenario] = {}


@dataclass(frozen=True, slots=True)
class PolicySpec:
    """One policy entry to evaluate, optionally parameterized by config JSON."""

    policy_id: str
    policy_name: str
    config: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TrialSpec:
    """One single trial key with resolved policy specification."""

    scenario_id: str
    policy_id: str
    policy_name: str
    seed: int
    config: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TrialOutcome:
    """Computed KPI summary and replan decision latencies for one completed trial."""

    scenario_id: str
    load_regime: str
    policy_id: str
    seed: int
    summary: dict[str, Any]
    latencies_ms: tuple[float, ...]
    wall_ms: float


class _TimedDispatcher:
    """Wrapper measuring per-decision wall-clock latency around a pure ``Dispatcher``."""

    def __init__(self, inner: Dispatcher) -> None:
        self._inner = inner
        self.name = inner.name
        self.version = inner.version
        self.latencies_ms: list[float] = []

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        started = time.perf_counter()
        actions = self._inner.decide(obs, ctx)
        self.latencies_ms.append((time.perf_counter() - started) * 1000.0)
        return actions


def parse_policy_spec(token: str) -> PolicySpec:
    """Parse ``policy`` or ``label=policy`` or ``label=policy@{json}`` syntax."""
    raw = token.strip()
    if not raw:
        raise ValueError("empty policy specification")
    label: str | None = None
    body = raw
    if "=" in raw:
        label, body = raw.split("=", 1)
        label = label.strip()
        body = body.strip()
        if not label or not body:
            raise ValueError(f"invalid policy specification {token!r}")

    config: dict[str, Any] | None = None
    if "@" in body:
        policy_name, cfg_text = body.split("@", 1)
        policy_name = policy_name.strip()
        loaded = json.loads(cfg_text)
        if not isinstance(loaded, dict):
            raise ValueError(f"policy config in {token!r} must be a JSON object")
        config = dict(loaded)
    else:
        policy_name = body

    # Validate eagerly so invalid policy names fail before dispatching worker pools.
    make(policy_name)
    return PolicySpec(
        policy_id=label or policy_name,
        policy_name=policy_name,
        config=config,
    )


def _init_worker(raw_scenarios: dict[str, dict[str, Any]]) -> None:
    """Cache parsed ``SimScenario`` objects once per spawned worker process."""
    global _WORKER_SCENARIOS
    _WORKER_SCENARIOS = {sid: parse_sim_scenario(payload) for sid, payload in raw_scenarios.items()}


def run_single_trial(
    spec: TrialSpec,
    raw_scenario: Mapping[str, Any] | None = None,
) -> TrialOutcome:
    """Run one ``(scenario, policy, seed)`` shift and evaluate KPI + decision latencies."""
    scenario = _WORKER_SCENARIOS.get(spec.scenario_id)
    if scenario is None:
        if raw_scenario is None:
            raise LookupError(f"scenario {spec.scenario_id!r} not loaded")
        scenario = parse_sim_scenario(raw_scenario)

    started = time.perf_counter()
    timed = _TimedDispatcher(make(spec.policy_name))
    run_id = f"BE-{spec.scenario_id}-{spec.policy_id}-{spec.seed}"
    engine = SimEngine.load(
        scenario,
        FleetWorld(scenario),
        timed,
        run_id=run_id,
        seed=spec.seed,
        config=spec.config,
    )
    events = []
    while not engine.outcome:
        events.extend(engine.step_to().events)
    wall_ms = (time.perf_counter() - started) * 1000.0

    evaluation = evaluate(
        scenario,
        events,
        run_id=run_id,
        policy=spec.policy_name,
        seed=spec.seed,
        replan_latency_ms=timed.latencies_ms,
    )
    summary = evaluation.summary.to_json()
    # Preserve the evaluation alias when distinct config profiles compare the same base policy.
    summary["policy"] = spec.policy_id
    return TrialOutcome(
        scenario_id=spec.scenario_id,
        load_regime=scenario.load_regime.value,
        policy_id=spec.policy_id,
        seed=spec.seed,
        summary=summary,
        latencies_ms=tuple(timed.latencies_ms),
        wall_ms=wall_ms,
    )


def execute_trials(
    specs: Sequence[TrialSpec],
    raw_scenarios: Mapping[str, Mapping[str, Any]],
    *,
    workers: int = 1,
    on_trial: Callable[[TrialOutcome], None] | None = None,
) -> list[TrialOutcome]:
    """Execute ``specs`` across ``workers`` processes and invoke ``on_trial`` as each completes."""
    if not specs:
        return []

    outcomes: list[TrialOutcome] = []
    if workers <= 1 or len(specs) <= 1:
        for spec in specs:
            outcome = run_single_trial(spec, raw_scenarios[spec.scenario_id])
            outcomes.append(outcome)
            if on_trial is not None:
                on_trial(outcome)
    else:
        subset = {spec.scenario_id: dict(raw_scenarios[spec.scenario_id]) for spec in specs}
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=workers,
            mp_context=ctx,
            initializer=_init_worker,
            initargs=(subset,),
        ) as pool:
            futures = {pool.submit(run_single_trial, spec): spec for spec in specs}
            for future in as_completed(futures):
                outcome = future.result()
                outcomes.append(outcome)
                if on_trial is not None:
                    on_trial(outcome)

    outcomes.sort(key=lambda item: (item.scenario_id, item.policy_id, item.seed))
    return outcomes
