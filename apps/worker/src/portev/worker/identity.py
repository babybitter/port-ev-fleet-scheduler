"""What the worker can do, and which code it is.

The API computes nothing and holds no kernel, so a worker is asked what
policies it has and under which version, and the answer is kept with every run
that is started. The fingerprint says which code computed a run: a hash of the
source of the domain kernel, the simulation kernel and the policies. It
changes when any of them changes, and nothing else in the repository moves it.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
from pathlib import Path
from typing import Any

# Register optional optimizer-backed rolling policies and lazy RL policy proxy
# so PyTorch is never imported unless ``rl_policy`` is selected (Roadmap Rule 2).
import portev.charging.policies as _charging_policies  # noqa: F401
from portev.contracts import CapabilitiesReply
from portev.contracts.generated.worker_reply_v1 import Limits, Policy
from portev.dispatch import make, names
from portev.sim import STATE_FORMAT
from portev.worker import protocol


def _register_optional_policies() -> None:
    """Register optional RL lazy proxy when ``portev-rl`` is installed in the environment."""
    with contextlib.suppress(ModuleNotFoundError):
        import portev.rl.lazy as _rl_lazy  # noqa: F401


_register_optional_policies()

MAX_UNACKNOWLEDGED = 8
"""How many batches the worker hands over before it waits for the API to keep some.

The fifth rule of the roadmap ("三个最容易卡壳的环节"): the API sets a limit on
the batches it has not said to have kept, and at it the worker stops advancing.
"""

CHECKED_ON = Limits(vehicles=10, chargers=3, tasks=40, shift_length_min=480.0)
"""The scale of the data set every policy is checked on. A larger scenario is not refused."""

THE_CODE = ("portev.domain", "portev.sim", "portev.dispatch")
"""The packages whose source is fingerprinted, in the order they are hashed."""

_fingerprint: str | None = None


def code_fingerprint() -> str:
    """SHA-256 of the source the worker computes with, found once for a process."""
    global _fingerprint
    if _fingerprint is None:
        into = hashlib.sha256()
        for package in THE_CODE:
            _hash_package(into, package)
        _fingerprint = into.hexdigest()
    return _fingerprint


def policies() -> list[Policy]:
    """The policies a run can be started under, by name, each with its version."""
    return [Policy(name=name, version=str(make(name).version)) for name in names()]


def capabilities() -> CapabilitiesReply:
    """What the worker says of itself when it is asked."""
    return CapabilitiesReply(
        kind=protocol.CAPABILITIES_SAID,
        request_id="",
        policies=policies(),
        state_format=STATE_FORMAT,
        max_unacknowledged_batches=MAX_UNACKNOWLEDGED,
        limits=CHECKED_ON,
        code_fingerprint=code_fingerprint(),
    )


def _hash_package(into: Any, name: str) -> None:
    """Hash every module of a package, by path and by content."""
    root = Path(str(importlib.import_module(name).__file__)).parent
    for path in sorted(root.rglob("*.py")):
        into.update(path.relative_to(root).as_posix().encode())
        into.update(b"\0")
        into.update(path.read_bytes())
        into.update(b"\0")
