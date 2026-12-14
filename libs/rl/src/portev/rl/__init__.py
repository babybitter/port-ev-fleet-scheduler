"""Port EV Fleet RL package: Gymnasium environment, padded encoder, MAPPO, and policy.

Heavy ML symbols (PyTorch / Gymnasium / NumPy) are exposed lazily via PEP 562
``__getattr__`` so worker subprocesses importing ``portev.rl.lazy`` do not load
``torch`` unless ``rl_policy`` is actually selected (Roadmap Rule 2).
"""

from __future__ import annotations

from typing import Any

from portev.rl.encoder import (
    CANDIDATE_FEATS,
    MAX_CHARGERS,
    MAX_NODES,
    MAX_TASKS,
    MAX_VEHICLES,
    OBS_DIM,
    OBS_SCHEMA_VERSION,
    EntityMaps,
)
from portev.rl.lazy import LazyRlPolicyDispatcher, register_lazy_rl_policy

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "MAX_CANDIDATES": ("portev.rl.env", "MAX_CANDIDATES"),
    "PortEvFleetEnv": ("portev.rl.env", "PortEvFleetEnv"),
    "RewardWeights": ("portev.rl.env", "RewardWeights"),
    "encode_candidate_features": ("portev.rl.encoder", "encode_candidate_features"),
    "encode_observation": ("portev.rl.encoder", "encode_observation"),
    "MappoActorEncoder": ("portev.rl.mappo", "MappoActorEncoder"),
    "MappoConfig": ("portev.rl.mappo", "MappoConfig"),
    "MappoNetwork": ("portev.rl.mappo", "MappoNetwork"),
    "count_parameters": ("portev.rl.mappo", "count_parameters"),
    "load_checkpoint": ("portev.rl.mappo", "load_checkpoint"),
    "save_checkpoint": ("portev.rl.mappo", "save_checkpoint"),
    "sha256_file": ("portev.rl.mappo", "sha256_file"),
    "RlPolicyDispatcher": ("portev.rl.policy", "RlPolicyDispatcher"),
    "register_rl_policy": ("portev.rl.policy", "register_rl_policy"),
}

__all__ = [
    "CANDIDATE_FEATS",
    "MAX_CHARGERS",
    "MAX_NODES",
    "MAX_TASKS",
    "MAX_VEHICLES",
    "OBS_DIM",
    "OBS_SCHEMA_VERSION",
    "EntityMaps",
    "LazyRlPolicyDispatcher",
    "register_lazy_rl_policy",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    mod = importlib.import_module(target[0])
    return getattr(mod, target[1])
