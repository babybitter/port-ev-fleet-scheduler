"""The kernel is held to what it promises: no I/O, no dependency, nothing of the
system outside itself.

CI runs this before anything is built on the kernel. The lookouts are tried on
code that breaks the promise too, so that a passing run says they can see.
"""

import ast
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PACKAGE = ROOT / "libs" / "domain" / "src" / "portev" / "domain"
PYPROJECT = ROOT / "libs" / "domain" / "pyproject.toml"

# What the kernel may take from the standard library: what computes, and nothing
# that reaches a file, a socket, the clock, the environment or another process.
PURE = frozenset(
    {
        "__future__",
        "collections",
        "dataclasses",
        "enum",
        "functools",
        "itertools",
        "math",
        "operator",
        "types",
        "typing",
    }
)
# The calls by which Python reaches outside, from whatever module they come.
REACHING_OUT = frozenset(
    {"breakpoint", "compile", "eval", "exec", "input", "open", "print", "__import__"}
)


def modules() -> list[Path]:
    return sorted(PACKAGE.glob("*.py"))


def named(path: Path) -> str:
    return path.name


def imports_of(source: str) -> set[str]:
    """The top-level names a piece of code imports from outside its own package."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def calls_out(source: str) -> set[str]:
    """The calls a piece of code makes to what reaches outside, by the name it is called by."""
    called: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                called.add(target.id)
            elif isinstance(target, ast.Attribute):
                called.add(target.attr)
    return called & REACHING_OUT


def imports_of_portev(source: str) -> set[str]:
    """What a piece of code imports under ``portev``, by module."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "portev" or node.module.startswith("portev."):
                found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names if alias.name.startswith("portev"))
    return found


def test_the_kernel_is_where_the_lookouts_look() -> None:
    # Otherwise every other test here would pass over no file at all.
    assert len(modules()) >= 10
    assert (PACKAGE / "__init__.py") in modules()


@pytest.mark.parametrize("path", modules(), ids=named)
def test_a_module_imports_only_what_is_pure(path: Path) -> None:
    imports = imports_of(path.read_text(encoding="utf-8"))

    outside = sorted(name for name in imports if name not in PURE and name != "portev")

    assert outside == [], f"{path.name} imports {outside}"


@pytest.mark.parametrize("path", modules(), ids=named)
def test_a_module_calls_nothing_that_reaches_outside(path: Path) -> None:
    assert calls_out(path.read_text(encoding="utf-8")) == set()


@pytest.mark.parametrize("path", modules(), ids=named)
def test_a_module_takes_nothing_of_the_system_from_another_package(path: Path) -> None:
    elsewhere = sorted(
        module
        for module in imports_of_portev(path.read_text(encoding="utf-8"))
        if module != "portev.domain" and not module.startswith("portev.domain.")
    )

    assert elsewhere == [], f"{path.name} imports {elsewhere}"


def test_the_kernel_declares_no_dependency() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]

    assert project["dependencies"] == []


def test_the_lookout_sees_an_import_that_is_not_pure() -> None:
    found = imports_of("import os\nfrom collections.abc import Mapping\nimport portev.contracts")

    assert found == {"os", "collections", "portev"}
    assert "os" not in PURE
    assert "pathlib" not in PURE
    assert "portev.contracts" not in {"portev.domain"}


def test_the_lookout_ignores_what_comes_from_the_kernels_own_package() -> None:
    assert imports_of("from ._values import require_text\nfrom . import units") == set()


def test_the_lookout_sees_a_call_that_reaches_out() -> None:
    seen = calls_out(
        "open('a.csv')\nprint(x)\nPath('a').open()\n"
        "__import__('os')\ncsv.reader(open(f))\ncompile(src, 'x', 'exec')\n"
    )

    assert seen == {"__import__", "compile", "open", "print"}


def test_the_lookout_leaves_alone_a_call_that_only_looks_like_one() -> None:
    assert calls_out("opened.append(1)\nmath.isclose(a, b)\nformat(x)\nproperty()") == set()
