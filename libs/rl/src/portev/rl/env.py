# Provenance: Gymnasium discrete-event adapter and 7-term KPI-aligned reward design
# inspired by `优秀开源项目/MutiRLScheduler/common/{env,rewards,observations}.py`,
# rebuilt around ``portev.sim.SimEngine`` with padded masks, strict reserve safety shields,
# and proper seed propagation.
"""Gymnasium environment wrapper around ``portev.sim.SimEngine`` for MAPPO training."""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import gymnasium as gym
import numpy as np
from gymnasium import spaces
from numpy.typing import NDArray

from portev.dispatch.rolling import LATE_BY_PRIORITY
from portev.rl.encoder import (
    CANDIDATE_FEATS,
    OBS_DIM,
    EntityMaps,
    encode_candidate_features,
    encode_observation,
)
from portev.sim import (
    Action,
    Assign,
    Assignment,
    Candidate,
    DecisionContext,
    FleetWorld,
    GiveUp,
    Observation,
    QualityStatus,
    SimEngine,
    SimScenario,
    TaskView,
    VehicleView,
)

MAX_CANDIDATES = 64
LOOKAHEAD_MIN = 30.0
MAX_LOOKAHEAD_TASKS = 10


@dataclass(frozen=True, slots=True)
class RewardWeights:
    """Seven KPI-aligned reward weights matching Doc 2 section 2.2.2."""

    weighted_tardiness: float = 0.25
    charge_queue: float = 0.08
    energy: float = 0.04
    energy_cost: float = 0.12
    low_battery: float = 0.15
    uncompleted: float = 3.0
    invalid_action: float = 2.0
    on_time_bonus: float = 1.5


@dataclass(frozen=True, slots=True)
class _ScoredCandidate:
    action: Assign
    assignment: Assignment
    features: NDArray[np.float32]


def _tariff_price_at(obs: Observation, minute: float) -> float:
    if not obs.tariff:
        return 0.5
    for period in obs.tariff:
        if period.window.start_min <= minute < period.window.end_min:
            return float(period.price_per_kwh)
    return float(obs.tariff[-1].price_per_kwh)


def _interval_tou_cost(
    obs: Observation, start_min: float, end_min: float, power_kw: float
) -> float:
    if end_min <= start_min + 1e-9 or power_kw <= 0.0 or not obs.tariff:
        return 0.0
    pts = sorted(
        {
            start_min,
            end_min,
            *(
                float(p.window.start_min)
                for p in obs.tariff
                if start_min < float(p.window.start_min) < end_min
            ),
            *(
                float(p.window.end_min)
                for p in obs.tariff
                if start_min < float(p.window.end_min) < end_min
            ),
        }
    )
    cost = 0.0
    for a, b in itertools.pairwise(pts):
        if b - a > 1e-9:
            cost += (b - a) / 60.0 * power_kw * _tariff_price_at(obs, 0.5 * (a + b))
    return cost


def enumerate_shielded_candidates(
    obs: Observation,
    ctx: DecisionContext,
) -> tuple[list[TaskView], list[VehicleView], list[_ScoredCandidate]]:
    """Build feasible direct & en-route charging candidates verified by ``ctx.preview``."""
    waiting = sorted(
        (tv for tv in obs.tasks.values() if str(tv.status.value) == "released"),
        key=lambda tv: (float(tv.task.deadline_min), int(tv.task.priority), tv.task_id),
    )[:MAX_LOOKAHEAD_TASKS]
    vehicles = sorted(
        (vv for vv in obs.vehicles.values() if vv.quality == QualityStatus.VALID),
        key=lambda vv: (float(vv.when_free.available_from_min), vv.vehicle_id),
    )[:10]
    cands: list[_ScoredCandidate] = []
    for tv in waiting:
        for vv in vehicles:
            direct = Assign(vv.vehicle_id, tv.task_id)
            out = ctx.preview(direct)
            if isinstance(out, Assignment):
                cands.append(
                    _ScoredCandidate(
                        action=direct,
                        assignment=out,
                        features=encode_candidate_features(obs, vv, tv, out, None),
                    )
                )
            for cid in sorted(obs.chargers):
                ch_ask = Assign(vv.vehicle_id, tv.task_id, cid)
                ch_out = ctx.preview(ch_ask)
                if isinstance(ch_out, Assignment):
                    cands.append(
                        _ScoredCandidate(
                            action=ch_ask,
                            assignment=ch_out,
                            features=encode_candidate_features(obs, vv, tv, ch_out, cid),
                        )
                    )
    return waiting, vehicles, cands[:MAX_CANDIDATES]


class _CaptureContext:
    """Lightweight ``DecisionContext`` proxy capturing candidates and previewing safely."""

    def __init__(self, inner: DecisionContext) -> None:
        self._inner = inner
        self.considered: list[Candidate] = []

    @property
    def scenario(self) -> SimScenario:
        return self._inner.scenario

    @property
    def config(self) -> Mapping[str, object] | None:
        return self._inner.config

    def rng(self, name: str) -> Any:
        return self._inner.rng(name)

    def preview(self, action: Action) -> Any:
        return self._inner.preview(action)

    def consider(self, *candidates: Candidate) -> None:
        self.considered.extend(candidates)
        self._inner.consider(*candidates)


class PortEvFleetEnv(gym.Env[NDArray[np.float32], Any]):
    """Gymnasium environment wrapping one or more ``SimScenario`` shift episodes.

    Observation is a padded ``OBS_DIM`` float32 vector. Action is an integer index
    into the current step's safety-shielded candidate list (with index ``>= valid``
    treated as an invalid action incurring ``invalid_action`` penalty and safe
    fallback so reserve SOC is never violated).
    """

    metadata: dict[str, Any] = {"render_modes": []}  # noqa: RUF012

    def __init__(
        self,
        scenarios: Sequence[SimScenario],
        *,
        reward_weights: RewardWeights = RewardWeights(),
        max_decisions: int = 600,
    ) -> None:
        super().__init__()
        if not scenarios:
            raise ValueError("PortEvFleetEnv requires at least one SimScenario")
        self._scenarios = tuple(scenarios)
        self._weights = reward_weights
        self._max_decisions = max(1, int(max_decisions))

        self.observation_space = spaces.Box(
            low=-10.0, high=10.0, shape=(OBS_DIM,), dtype=np.float32
        )
        self.action_space: spaces.Space[Any] = spaces.Discrete(MAX_CANDIDATES)

        self._scenario_idx = 0
        self._engine: SimEngine | None = None
        self._scenario: SimScenario | None = None
        self._pending_obs: Observation | None = None
        self._pending_ctx: DecisionContext | None = None
        self._pending_cands: list[_ScoredCandidate] = []
        self._pending_waiting: list[TaskView] = []
        self._steps = 0
        self._invalid_actions = 0
        self._cum_reward = 0.0
        self._prev_completed = 0
        self._prev_energy_kwh = 0.0
        self._episode_seed = 0

    @property
    def candidate_count(self) -> int:
        """Number of valid safety-shielded candidates at the current decision point."""
        return len(self._pending_cands)

    def candidate_features_matrix(self) -> NDArray[np.float32]:
        """Return ``(MAX_CANDIDATES, CANDIDATE_FEATS)`` padded candidate feature matrix."""
        mat = np.zeros((MAX_CANDIDATES, CANDIDATE_FEATS), dtype=np.float32)
        for idx, cand in enumerate(self._pending_cands):
            mat[idx] = cand.features
        return mat

    def action_mask(self) -> NDArray[np.bool_]:
        """Boolean mask of shape ``(MAX_CANDIDATES,)``; all False when nothing can be done."""
        mask = np.zeros(MAX_CANDIDATES, dtype=np.bool_)
        mask[: len(self._pending_cands)] = True
        return mask

    def _build_engine(self, scenario: SimScenario, seed: int) -> SimEngine:
        captured: dict[str, Any] = {}

        class _PauseDispatcher:
            name = "rl_pause"
            version = "1.0.0"

            def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
                captured["obs"] = obs
                captured["ctx"] = ctx
                captured["waiting"], _, captured["cands"] = enumerate_shielded_candidates(obs, ctx)
                return ()

        engine = SimEngine.load(
            scenario,
            FleetWorld(scenario),
            _PauseDispatcher(),
            run_id=f"rl-{scenario.scenario_id}-{seed}",
            seed=seed,
        )
        # Advance past trigger='initial' (before t=0 task.released events are popped).
        for _ in range(4):
            captured.clear()
            res = engine.step_to(stop_at_decision_point=True)
            if captured.get("waiting"):
                break
            if res.finished or engine.outcome:
                break
        self._pending_obs = captured.get("obs")
        self._pending_ctx = captured.get("ctx")
        self._pending_waiting = list(captured.get("waiting", []))
        self._pending_cands = list(captured.get("cands", []))
        return engine

    def _prepare_candidates(self, obs: Observation | None, ctx: DecisionContext | None) -> None:
        if obs is None or ctx is None:
            self._pending_waiting = []
            self._pending_cands = []
            return
        waiting, _vehicles, cands = enumerate_shielded_candidates(obs, ctx)
        self._pending_waiting = waiting
        self._pending_cands = cands

    def _current_vector(self) -> tuple[NDArray[np.float32], EntityMaps]:
        assert self._pending_obs is not None
        node_count = len(self._scenario.domain.nodes) if self._scenario is not None else 12
        return encode_observation(
            self._pending_obs,
            waiting_tasks=self._pending_waiting,
            node_count=node_count,
        )

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[NDArray[np.float32], dict[str, Any]]:
        super().reset(seed=seed)
        opts = options or {}
        if "scenario_index" in opts:
            self._scenario_idx = int(opts["scenario_index"]) % len(self._scenarios)
        else:
            self._scenario_idx = (self._scenario_idx + 1) % len(self._scenarios)

        scenario = self._scenarios[self._scenario_idx]
        ep_seed = int(seed if seed is not None else scenario.domain.seed)
        self._episode_seed = ep_seed
        self._scenario = scenario
        self._steps = 0
        self._invalid_actions = 0
        self._cum_reward = 0.0
        self._prev_completed = 0
        self._prev_energy_kwh = 0.0

        self._engine = self._build_engine(scenario, ep_seed)
        obs_vec, _ = self._current_vector()
        info: dict[str, Any] = {
            "scenario_id": scenario.scenario_id,
            "seed": ep_seed,
            "action_mask": self.action_mask(),
            "candidate_features": self.candidate_features_matrix(),
        }
        return obs_vec, info

    def _low_soc_ratio(self, obs: Observation) -> float:
        valid = [v for v in obs.vehicles.values() if v.quality == QualityStatus.VALID]
        if not valid:
            return 0.0
        low = sum(
            1
            for v in valid
            if float(v.when_free.soc_pct) <= float(v.when_free.vehicle.charge_threshold_pct)
        )
        return low / len(valid)

    def step(self, action: int) -> tuple[NDArray[np.float32], float, bool, bool, dict[str, Any]]:
        assert self._engine is not None and self._pending_obs is not None
        obs_before = self._pending_obs
        ctx_before = self._pending_ctx
        assert ctx_before is not None

        action_int = int(action)
        n_valid = len(self._pending_cands)
        invalid = False
        chosen_action: Action

        if n_valid == 0:
            if self._pending_waiting:
                first = self._pending_waiting[0]
                chosen_action = GiveUp(
                    first.task_id, "no_feasible_vehicle", "rl safety shield: no feasible vehicle"
                )
            else:
                # No waiting task at all: advance to the next decision point by doing nothing.
                chosen_action = GiveUp("", "noop", "rl safety shield: nothing to decide")
        elif 0 <= action_int < n_valid:
            cand = self._pending_cands[action_int]
            verified = ctx_before.preview(cand.action)
            if isinstance(verified, Assignment):
                chosen_action = Assign(
                    cand.action.vehicle_id,
                    cand.action.task_id,
                    cand.action.charger_id,
                    cand.action.charge_to_kwh,
                    f"rl_policy candidate #{action_int}",
                )
            else:
                invalid = True
                fallback = self._pending_cands[0]
                chosen_action = fallback.action
        else:
            invalid = True
            fallback = self._pending_cands[0]
            chosen_action = fallback.action

        if invalid:
            self._invalid_actions += 1

        charge_wait_min = 0.0
        tou_cost = 0.0
        if isinstance(chosen_action, Assign) and chosen_action.vehicle_id and chosen_action.task_id:
            preview_out = ctx_before.preview(chosen_action)
            if isinstance(preview_out, Assignment):
                charge_wait_min = float(preview_out.charge_wait_min)
                if preview_out.charge is not None and chosen_action.charger_id is not None:
                    cid = chosen_action.charger_id
                    if cid in obs_before.chargers:
                        power_kw = float(obs_before.chargers[cid].charger.power_kw)
                        tou_cost = _interval_tou_cost(
                            obs_before,
                            float(preview_out.charge.start_min),
                            float(preview_out.charge.end_min),
                            power_kw,
                        )

        decided_flag = {"done": False}
        captured_next: dict[str, Any] = {}

        class _OneStepDispatcher:
            name = "rl_step"
            version = "1.0.0"

            def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
                if not decided_flag["done"]:
                    decided_flag["done"] = True
                    return (chosen_action,)
                captured_next["obs"] = obs
                captured_next["ctx"] = ctx
                captured_next["waiting"], _, captured_next["cands"] = enumerate_shielded_candidates(
                    obs, ctx
                )
                return ()

        self._engine._dispatcher = _OneStepDispatcher()
        step_res = self._engine.step_to(stop_at_decision_point=True)
        # Advance across empty decision points until waiting tasks exist or shift ends.
        while not self._engine.outcome and not captured_next.get("waiting"):
            captured_next.clear()
            step_res = self._engine.step_to(stop_at_decision_point=True)
        if self._pending_obs is None:
            self._pending_obs = obs_before
        self._pending_waiting = list(captured_next.get("waiting", []))
        self._pending_cands = list(captured_next.get("cands", []))
        self._steps += 1

        # Compute incremental KPI-aligned 7-term reward.
        completed_now = sum(
            1
            for tv in obs_before.tasks.values()
            if str(tv.status.value) in {"completed", "completed_after_shift"}
        )
        delta_tardiness = 0.0
        delta_energy = 0.0
        on_time_completed = 0
        for ev in step_res.events:
            payload: Mapping[str, Any] = ev.payload
            if ev.type == "task.completed":
                if bool(payload.get("on_time", False)):
                    on_time_completed += 1
                tard = float(cast(Any, payload.get("tardiness_min", 0.0)))
                tid = str(payload.get("task_id", ""))
                tv = obs_before.tasks.get(tid)
                prio = int(tv.task.priority) if tv is not None else 2
                delta_tardiness += LATE_BY_PRIORITY.get(prio, 1.0) * tard
            elif ev.type == "task.completed_after_shift":
                tid = str(payload.get("task_id", ""))
                tv = obs_before.tasks.get(tid)
                prio = int(tv.task.priority) if tv is not None else 2
                delta_tardiness += LATE_BY_PRIORITY.get(prio, 1.0) * max(
                    0.0, float(cast(Any, payload.get("tardiness_min", 1.0)))
                )
            elif ev.type == "vehicle.task_finished":
                delta_energy += max(0.0, float(cast(Any, payload.get("energy_kwh", 0.0))))

        obs_after = self._pending_obs or obs_before
        remaining_unassigned = sum(
            1 for tv in obs_after.tasks.values() if str(tv.status.value) == "released"
        )
        low_soc = self._low_soc_ratio(obs_after)

        w = self._weights
        reward = (
            -w.weighted_tardiness * delta_tardiness
            - w.charge_queue * charge_wait_min
            - w.energy * delta_energy
            - w.energy_cost * tou_cost
            - w.low_battery * low_soc
            - (w.invalid_action if invalid else 0.0)
            + w.on_time_bonus * on_time_completed
        )

        terminated = bool(self._engine.outcome)
        truncated = self._steps >= self._max_decisions and not terminated
        if terminated:
            reward -= w.uncompleted * remaining_unassigned

        self._cum_reward += reward
        self._prev_completed = completed_now
        self._prev_energy_kwh += delta_energy

        next_vec, _ = self._current_vector()
        info: dict[str, Any] = {
            "scenario_id": self._scenario.scenario_id if self._scenario else "",
            "step": self._steps,
            "invalid_action": invalid,
            "invalid_actions": self._invalid_actions,
            "on_time_completed": on_time_completed,
            "delta_tardiness": delta_tardiness,
            "charge_wait_min": charge_wait_min,
            "tou_cost": tou_cost,
            "remaining_unassigned": remaining_unassigned,
            "action_mask": self.action_mask(),
            "candidate_features": self.candidate_features_matrix(),
        }
        return next_vec, float(reward), terminated, truncated, info
