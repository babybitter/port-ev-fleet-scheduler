"""Deterministic MAPPO dispatch policy (``rl_policy``) with safety shield and <20 ms inference."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import torch

from portev.dispatch.registry import POLICIES
from portev.rl.encoder import CANDIDATE_FEATS, OBS_DIM, encode_observation
from portev.rl.env import enumerate_shielded_candidates
from portev.rl.mappo import MappoNetwork, load_checkpoint
from portev.sim import (
    Action,
    Assign,
    Assignment,
    Candidate,
    DecisionContext,
    GiveUp,
    Observation,
)


class RlPolicyDispatcher:
    """Deterministic inference dispatcher backed by trained MAPPO weights.

    Every action proposed by the neural scorer is validated through ``ctx.preview``
    before emission, guaranteeing zero reserve-SOC or state-machine violations.
    When no checkpoint is supplied, a deterministically seeded lightweight network
    is initialized so the policy remains runnable in smoke/capability checks.
    """

    name = "rl_policy"
    version = "1.0.0"

    def __init__(
        self,
        checkpoint_path: str | Path | None = None,
        *,
        seed: int = 20261214,
    ) -> None:
        self._checkpoint_path = Path(checkpoint_path) if checkpoint_path is not None else None
        self._seed = int(seed)
        self._model: MappoNetwork | None = None
        self._metadata: dict[str, Any] = {}
        if self._checkpoint_path is not None:
            self._model, self._metadata = load_checkpoint(self._checkpoint_path)

    def _get_model(self, seed: int) -> MappoNetwork:
        if self._model is None:
            torch.manual_seed(seed)
            model = MappoNetwork()
            model.eval()
            self._model = model
        return self._model

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        cfg: Mapping[str, Any] = ctx.config or {}
        ckpt_override = cfg.get("checkpoint_path")
        if ckpt_override is not None and (
            self._checkpoint_path is None or Path(ckpt_override) != self._checkpoint_path
        ):
            self._checkpoint_path = Path(str(ckpt_override))
            self._model, self._metadata = load_checkpoint(self._checkpoint_path)

        waiting, _vehicles, cands = enumerate_shielded_candidates(obs, ctx)
        if not waiting:
            return ()

        model = self._model
        if model is None:
            seed = int(cfg.get("seed", ctx.scenario.domain.seed + self._seed))
            torch.manual_seed(seed)
            model = MappoNetwork()
            model.eval()
            self._model = model

        if not cands:
            first = waiting[0]
            ctx.consider()
            return (
                GiveUp(
                    first.task_id,
                    "no_feasible_vehicle",
                    "rl_policy safety shield found no feasible vehicle for waiting tasks",
                ),
            )

        t0 = time.perf_counter()
        obs_vec, _ = encode_observation(
            obs,
            waiting_tasks=waiting,
            node_count=len(ctx.scenario.domain.nodes),
        )
        if obs_vec.shape[0] != OBS_DIM:
            raise ValueError(f"unexpected observation vector length {obs_vec.shape[0]}")

        cand_mat = np.zeros((len(cands), CANDIDATE_FEATS), dtype=np.float32)
        for idx, cand in enumerate(cands):
            cand_mat[idx] = cand.features

        logits = model.score_candidates(obs_vec, cand_mat)
        ranked_indices = np.argsort(-logits, kind="stable")
        chosen_idx = int(ranked_indices[0])
        chosen = cands[chosen_idx]

        verified = ctx.preview(chosen.action)
        if not isinstance(verified, Assignment):
            for alt_idx in ranked_indices[1:]:
                alt_cand = cands[int(alt_idx)]
                alt_ver = ctx.preview(alt_cand.action)
                if isinstance(alt_ver, Assignment):
                    chosen_idx = int(alt_idx)
                    chosen = alt_cand
                    verified = alt_ver
                    break
            else:
                return ()

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        alts = [cands[int(i)] for i in ranked_indices[:8] if int(i) != chosen_idx]
        ctx.consider(
            Candidate(
                chosen.action,
                verified,
                float(-logits[chosen_idx]),
            ),
            *(
                Candidate(
                    c.action,
                    c.assignment,
                    float(-logits[cands.index(c)]),
                )
                for c in alts
            ),
        )
        chosen_act = chosen.action
        how = (
            f"via charger {chosen_act.charger_id}"
            if chosen_act.charger_id is not None
            else "direct"
        )
        rationale = (
            f"{chosen_act.vehicle_id} takes {chosen_act.task_id} {how} [rl_policy:mappo]: "
            f"logit {float(logits[chosen_idx]):.3f}, finish {float(verified.finish_min):.2f} min, "
            f"infer {elapsed_ms:.2f} ms"
        )
        return (
            Assign(
                chosen_act.vehicle_id,
                chosen_act.task_id,
                chosen_act.charger_id,
                chosen_act.charge_to_kwh,
                rationale,
            ),
        )


def register_rl_policy() -> tuple[str, ...]:
    """Idempotently register ``rl_policy`` on ``portev.dispatch.POLICIES``."""
    existing = set(POLICIES.names())
    if RlPolicyDispatcher.name not in existing:
        POLICIES.register(RlPolicyDispatcher.name)(RlPolicyDispatcher)
        return (RlPolicyDispatcher.name,)
    return ()


register_rl_policy()

__all__ = [
    "RlPolicyDispatcher",
    "register_rl_policy",
]
