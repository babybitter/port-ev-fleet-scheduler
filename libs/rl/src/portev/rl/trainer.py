"""Deterministic CPU MAPPO trainer and policy evaluator over ``PortEvFleetEnv``."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from numpy.typing import NDArray

from portev.rl.env import MAX_CANDIDATES, PortEvFleetEnv, RewardWeights
from portev.rl.mappo import MappoConfig, MappoNetwork, save_checkpoint
from portev.sim import SimScenario


@dataclass(frozen=True, slots=True)
class MappoTrainConfig:
    """Training hyperparameters with full seed control for bit-exact reproducibility."""

    episodes: int = 4
    seed: int = 20261214
    lr: float = 2e-3
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip_eps: float = 0.2
    ppo_epochs: int = 3
    value_coef: float = 0.5
    entropy_coef: float = 0.01
    max_grad_norm: float = 0.5
    d_model: int = 32
    nhead: int = 4
    num_layers: int = 1


@dataclass(frozen=True, slots=True)
class EpisodeMetrics:
    """Per-episode training/evaluation metrics for reproducible learning curves.

    ``wall_s`` is recorded for reporting but excluded from equality so that two
    same-seed runs are compared on their decisions and rewards alone.
    """

    episode: int
    scenario_id: str
    seed: int
    steps: int
    total_reward: float
    on_time_completed: int
    total_tardiness_min: float
    invalid_actions: int
    wall_s: float = 0.0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, EpisodeMetrics):
            return NotImplemented
        return (
            self.episode == other.episode
            and self.scenario_id == other.scenario_id
            and self.seed == other.seed
            and self.steps == other.steps
            and self.total_reward == other.total_reward
            and self.on_time_completed == other.on_time_completed
            and self.total_tardiness_min == other.total_tardiness_min
            and self.invalid_actions == other.invalid_actions
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.episode,
                self.scenario_id,
                self.seed,
                self.steps,
                self.total_reward,
                self.on_time_completed,
                self.total_tardiness_min,
                self.invalid_actions,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "episode": self.episode,
            "scenario_id": self.scenario_id,
            "seed": self.seed,
            "steps": self.steps,
            "total_reward": round(self.total_reward, 4),
            "on_time_completed": self.on_time_completed,
            "total_tardiness_min": round(self.total_tardiness_min, 4),
            "invalid_actions": self.invalid_actions,
            "wall_s": round(self.wall_s, 3),
        }


@dataclass(frozen=True, slots=True)
class TrainingResult:
    """Output of ``train_mappo`` containing the trained model, curve, and checkpoint hash."""

    model: MappoNetwork
    curve: tuple[EpisodeMetrics, ...]
    checkpoint_path: Path | None
    weights_hash: str | None
    wall_s: float


def _seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _masked_categorical(
    logits: torch.Tensor, mask: torch.Tensor
) -> torch.distributions.Categorical:
    mask_b = mask.bool()
    if mask_b.ndim == 1:
        effective = mask_b if bool(mask_b.any()) else torch.ones_like(mask_b)
    else:
        has_any = mask_b.any(dim=-1, keepdim=True)
        effective = torch.where(has_any, mask_b, torch.ones_like(mask_b))
    masked = logits.masked_fill(~effective, -1e9)
    return torch.distributions.Categorical(logits=masked)


def _compute_gae(
    rewards: Sequence[float],
    values: Sequence[float],
    gamma: float,
    gae_lambda: float,
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    n = len(rewards)
    adv = np.zeros(n, dtype=np.float32)
    last_gae = 0.0
    for t in range(n - 1, -1, -1):
        next_val = values[t + 1] if t + 1 < n else 0.0
        delta = rewards[t] + gamma * next_val - values[t]
        last_gae = delta + gamma * gae_lambda * last_gae
        adv[t] = last_gae
    returns = adv + np.asarray(values, dtype=np.float32)
    if n > 1 and float(adv.std()) > 1e-6:
        adv = (adv - float(adv.mean())) / (float(adv.std()) + 1e-8)
    return adv, returns


def train_mappo(
    scenarios: Sequence[SimScenario],
    config: MappoTrainConfig | None = None,
    *,
    reward_weights: RewardWeights | None = None,
    checkpoint_path: Path | None = None,
) -> TrainingResult:
    """Train a shared-parameter MAPPO policy deterministically on ``scenarios``."""
    cfg_eff = config or MappoTrainConfig()
    rw_eff = reward_weights or RewardWeights()
    t0 = time.perf_counter()
    _seed_everything(cfg_eff.seed)

    env = PortEvFleetEnv(scenarios, reward_weights=rw_eff)
    model_cfg = MappoConfig(
        d_model=cfg_eff.d_model,
        nhead=cfg_eff.nhead,
        num_layers=cfg_eff.num_layers,
    )
    model = MappoNetwork(model_cfg)
    model.train()
    optimizer = torch.optim.Adam(model.parameters(), lr=cfg_eff.lr)

    curve: list[EpisodeMetrics] = []
    for ep in range(1, cfg_eff.episodes + 1):
        ep_t0 = time.perf_counter()
        ep_seed = cfg_eff.seed + ep - 1
        obs_vec, info = env.reset(
            seed=ep_seed,
            options={"scenario_index": (ep - 1) % len(scenarios)},
        )
        scenario_id = str(info["scenario_id"])

        obs_buf: list[NDArray[np.float32]] = []
        cand_buf: list[NDArray[np.float32]] = []
        mask_buf: list[NDArray[np.bool_]] = []
        act_buf: list[int] = []
        logp_buf: list[float] = []
        val_buf: list[float] = []
        rew_buf: list[float] = []

        total_on_time = 0
        total_tardiness = 0.0
        done = False

        while not done:
            cand_feats = info["candidate_features"]
            mask = info["action_mask"]
            obs_t = torch.as_tensor(obs_vec, dtype=torch.float32)
            cand_t = torch.as_tensor(cand_feats, dtype=torch.float32)
            mask_t = torch.as_tensor(mask, dtype=torch.bool)

            with torch.no_grad():
                logits = model.logits(obs_t, cand_t, mask_t)
                dist = _masked_categorical(logits, mask_t)
                action_t = dist.sample()
                logp = float(dist.log_prob(action_t).item())
                val = float(model.value(obs_t).item())
                action_int = int(action_t.item())

            obs_buf.append(obs_vec)
            cand_buf.append(cand_feats)
            mask_buf.append(mask)
            act_buf.append(action_int)
            logp_buf.append(logp)
            val_buf.append(val)

            obs_vec, reward, terminated, truncated, info = env.step(action_int)
            rew_buf.append(reward)
            total_on_time += int(info["on_time_completed"])
            total_tardiness += float(info["delta_tardiness"])
            done = terminated or truncated

        adv_arr, ret_arr = _compute_gae(rew_buf, val_buf, cfg_eff.gamma, cfg_eff.gae_lambda)
        if obs_buf:
            obs_b = torch.as_tensor(np.stack(obs_buf), dtype=torch.float32)
            cand_b = torch.as_tensor(np.stack(cand_buf), dtype=torch.float32)
            mask_b = torch.as_tensor(np.stack(mask_buf), dtype=torch.bool)
            act_b = torch.as_tensor(act_buf, dtype=torch.long)
            old_logp_b = torch.as_tensor(logp_buf, dtype=torch.float32)
            adv_b = torch.as_tensor(adv_arr, dtype=torch.float32)
            ret_b = torch.as_tensor(ret_arr, dtype=torch.float32)

            for _ in range(cfg_eff.ppo_epochs):
                logits_b = model.logits(obs_b, cand_b, mask_b)
                dist_b = _masked_categorical(logits_b, mask_b)
                new_logp_b = dist_b.log_prob(act_b)
                ratio = torch.exp(new_logp_b - old_logp_b)
                surr1 = ratio * adv_b
                surr2 = torch.clamp(ratio, 1.0 - cfg_eff.clip_eps, 1.0 + cfg_eff.clip_eps) * adv_b
                policy_loss = -torch.min(surr1, surr2).mean()

                values_b = model.value(obs_b)
                value_loss = nn.functional.mse_loss(values_b, ret_b)
                entropy = dist_b.entropy().mean()
                loss = (
                    policy_loss + cfg_eff.value_coef * value_loss - cfg_eff.entropy_coef * entropy
                )

                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), cfg_eff.max_grad_norm)
                optimizer.step()

        ep_metrics = EpisodeMetrics(
            episode=ep,
            scenario_id=scenario_id,
            seed=ep_seed,
            steps=len(rew_buf),
            total_reward=float(sum(rew_buf)),
            on_time_completed=total_on_time,
            total_tardiness_min=total_tardiness,
            invalid_actions=int(info["invalid_actions"]),
            wall_s=time.perf_counter() - ep_t0,
        )
        curve.append(ep_metrics)

    model.eval()
    weights_hash: str | None = None
    if checkpoint_path is not None:
        weights_hash = save_checkpoint(
            checkpoint_path,
            model,
            metadata={
                "algorithm": "mappo",
                "seed": cfg_eff.seed,
                "episodes": cfg_eff.episodes,
                "scenarios": [s.scenario_id for s in scenarios],
                "curve": [m.to_dict() for m in curve],
            },
        )
    return TrainingResult(
        model=model,
        curve=tuple(curve),
        checkpoint_path=checkpoint_path,
        weights_hash=weights_hash,
        wall_s=time.perf_counter() - t0,
    )


def evaluate_mappo_model(
    model: MappoNetwork,
    scenarios: Sequence[SimScenario],
    *,
    seed: int = 20261214,
) -> list[EpisodeMetrics]:
    """Run deterministic greedy rollout of ``model`` over ``scenarios``."""
    model.eval()
    env = PortEvFleetEnv(scenarios)
    results: list[EpisodeMetrics] = []
    for idx, sc in enumerate(scenarios):
        t0 = time.perf_counter()
        ep_seed = int(sc.domain.seed) if seed == 0 else seed + idx
        obs_vec, info = env.reset(seed=ep_seed, options={"scenario_index": idx})
        total_reward = 0.0
        total_on_time = 0
        total_tardiness = 0.0
        steps = 0
        done = False
        while not done:
            mask = info["action_mask"]
            if not bool(mask.any()):
                action_int = 0
            else:
                cand_feats = info["candidate_features"][:MAX_CANDIDATES]
                logits = model.score_candidates(obs_vec, cand_feats, mask)
                action_int = int(np.argmax(logits))
            obs_vec, reward, terminated, truncated, info = env.step(action_int)
            total_reward += reward
            total_on_time += int(info["on_time_completed"])
            total_tardiness += float(info["delta_tardiness"])
            steps += 1
            done = terminated or truncated
        results.append(
            EpisodeMetrics(
                episode=idx + 1,
                scenario_id=sc.scenario_id,
                seed=ep_seed,
                steps=steps,
                total_reward=total_reward,
                on_time_completed=total_on_time,
                total_tardiness_min=total_tardiness,
                invalid_actions=int(info["invalid_actions"]),
                wall_s=time.perf_counter() - t0,
            )
        )
    return results
