"""What the worker says of itself: which policies it has, and which code it is.

The API holds no kernel and computes nothing, so it asks a worker. The answer
is kept with every run that is started, and says which code computed it.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from portev.contracts import Limits, Policy, the_capabilities
from portev.dispatch import make, names
from portev.sim import STATE_FORMAT
from portev.worker import identity

SIXTY_FOUR_OF_HEX = re.compile(r"[0-9a-f]{64}")
THE_KERNELS = ("portev.domain", "portev.sim", "portev.dispatch")
# The policies every environment has, whatever optional extras are installed.
# ``rl_policy`` is registered by ``portev.rl.lazy`` only where ``portev-rl`` is
# installed, so it is asked for by name only when that import can succeed.
CERTAIN_POLICIES = ("cpsat_rolling", "fcfs_baseline", "joint_rolling", "rolling_heuristic")
RL_IS_INSTALLED = importlib.util.find_spec("portev.rl") is not None


@pytest.fixture
def code_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A package standing in for the kernels, alone under ``THE_CODE`` and not yet imported."""
    package = tmp_path / "fingerprinted"
    (package / "inner").mkdir(parents=True)
    (package / "__init__.py").write_text("A = 1\n", encoding="utf-8")
    (package / "inner" / "__init__.py").write_text("B = 2\n", encoding="utf-8")
    (package / "inner" / "module.py").write_text("C = 3\n", encoding="utf-8")
    # A test before may have imported a package of that name: it is not this one.
    monkeypatch.delitem(sys.modules, "fingerprinted", raising=False)
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(identity, "THE_CODE", ("fingerprinted",))
    monkeypatch.setattr(identity, "_fingerprint", None)
    return package


def the_fingerprint_again() -> str:
    identity._fingerprint = None
    return identity.code_fingerprint()


# --- the code it is ----------------------------------------------------------------------------


def test_the_fingerprint_is_sixty_four_signs_of_hex_and_found_once_for_a_process() -> None:
    found = identity.code_fingerprint()

    assert SIXTY_FOUR_OF_HEX.fullmatch(found)
    assert identity.code_fingerprint() == found


def test_the_fingerprint_is_of_the_kernels_that_compute_a_run_and_of_nothing_else() -> None:
    assert identity.THE_CODE == THE_KERNELS


def test_the_fingerprint_is_the_same_for_the_same_code(code_of_its_own: Path) -> None:
    assert identity.code_fingerprint() == the_fingerprint_again()


@pytest.mark.parametrize(
    "module",
    ["__init__.py", "inner/__init__.py", "inner/module.py"],
)
def test_the_fingerprint_moves_when_any_module_of_the_code_moves(
    code_of_its_own: Path, module: str
) -> None:
    before = identity.code_fingerprint()

    (code_of_its_own / module).write_text("CHANGED = True\n", encoding="utf-8")

    assert the_fingerprint_again() != before


def test_the_fingerprint_stays_while_a_file_outside_the_code_moves(code_of_its_own: Path) -> None:
    before = identity.code_fingerprint()

    (code_of_its_own.parent / "elsewhere.py").write_text("CHANGED = True\n", encoding="utf-8")
    (code_of_its_own.parent / "fingerprinted.txt").write_text("not a module\n", encoding="utf-8")

    assert the_fingerprint_again() == before


def test_the_fingerprint_moves_when_a_module_is_added(code_of_its_own: Path) -> None:
    before = identity.code_fingerprint()

    (code_of_its_own / "inner" / "added.py").write_text("D = 4\n", encoding="utf-8")

    assert the_fingerprint_again() != before


# --- what it can do ----------------------------------------------------------------------------


def test_every_policy_of_the_registry_is_named_with_its_version() -> None:
    assert [policy.model_dump() for policy in identity.policies()] == [
        Policy(name=name, version=str(make(name).version)).model_dump() for name in names()
    ]
    # Every policy is named, and nothing is named that is not registered: the
    # list is read from the registry rather than written out, so an optional
    # policy is reported exactly where it is installed.
    assert [policy.name for policy in identity.policies()] == list(names())
    assert set(CERTAIN_POLICIES) <= set(names())
    assert ("rl_policy" in names()) is RL_IS_INSTALLED


def test_what_a_worker_says_of_itself_is_what_the_api_tells_a_client() -> None:
    said = identity.capabilities()

    assert (said.kind, said.request_id) == ("capabilities", "")
    told = the_capabilities(said)
    assert [policy.model_dump() for policy in told.policies] == [
        policy.model_dump() for policy in identity.policies()
    ]
    assert told.state_format == STATE_FORMAT
    assert told.max_unacknowledged_batches == identity.MAX_UNACKNOWLEDGED == 8
    assert told.limits == Limits(vehicles=10, chargers=3, tasks=40, shift_length_min=480.0)
    assert told.code_fingerprint == identity.code_fingerprint()


def test_the_worker_is_checked_on_the_scale_of_the_data_set() -> None:
    assert identity.CHECKED_ON.vehicles == 10
    assert identity.CHECKED_ON.chargers == 3
    assert identity.CHECKED_ON.tasks == 40
    assert identity.CHECKED_ON.shift_length_min == 480.0


def test_optional_rl_registration_tolerates_missing_portev_rl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "portev.rl", None)
    monkeypatch.setitem(sys.modules, "portev.rl.lazy", None)

    identity._register_optional_policies()
