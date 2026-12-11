"""Guards for the workspace toolchain itself."""

import importlib
import sys

import pytest

# One entry per uv workspace member; mirrors [tool.uv.sources] in the root pyproject.
WORKSPACE_MEMBERS = (
    "portev.api",
    "portev.batch_eval",
    "portev.charging",
    "portev.contracts",
    "portev.dispatch",
    "portev.domain",
    "portev.eval",
    "portev.persistence",
    "portev.rl",
    "portev.sim",
    "portev.train",
    "portev.worker",
)


def test_interpreter_is_the_pinned_python_minor() -> None:
    assert sys.version_info[:2] == (3, 12)


@pytest.mark.parametrize("module", WORKSPACE_MEMBERS)
def test_workspace_member_is_importable(module: str) -> None:
    """A fresh checkout must be able to import every member after `uv sync`."""
    package = importlib.import_module(module)
    assert package.__path__ is not None
