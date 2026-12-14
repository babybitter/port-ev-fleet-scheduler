"""Zero-PyTorch lazy registration helper for ``rl_policy``.

Importing this module does NOT import ``torch``, ``numpy``, or ``gymnasium`` so
worker subprocesses and API capability probes start in milliseconds, honoring
Roadmap Rule 2 ("PyTorch is only lazily imported when the RL policy is selected").
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from portev.dispatch.registry import POLICIES
from portev.sim import Action, DecisionContext, Observation


class LazyRlPolicyDispatcher:
    """Lazy proxy registering ``rl_policy`` without importing PyTorch at process startup."""

    name = "rl_policy"
    version = "1.0.0"

    def __init__(self) -> None:
        self._inner: Any = None

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        if self._inner is None:
            from portev.rl.policy import RlPolicyDispatcher

            self._inner = RlPolicyDispatcher()
        return self._inner.decide(obs, ctx)


def register_lazy_rl_policy() -> tuple[str, ...]:
    """Idempotently register the lazy ``rl_policy`` proxy on ``portev.dispatch.POLICIES``."""
    if LazyRlPolicyDispatcher.name not in POLICIES.names():
        POLICIES.register(LazyRlPolicyDispatcher.name)(LazyRlPolicyDispatcher)
        return (LazyRlPolicyDispatcher.name,)
    return ()


register_lazy_rl_policy()

__all__ = ["LazyRlPolicyDispatcher", "register_lazy_rl_policy"]
