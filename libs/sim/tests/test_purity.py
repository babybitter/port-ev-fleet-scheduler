"""The simulation kernel, the policies and the evaluation are held to what they
promise: no I/O, nothing of the machine, and nothing of the system outside
themselves, the kernel and the domain kernel.

It is what lets the same kernel run a shift for the browser, for an evaluation
of thirty scenarios and for a policy in training, and be saved as JSON and
taken up again in another process. A policy is asked inside that kernel, in
the same process, so it is held to the same. CI runs this before anything is
built on the kernel. The lookouts are tried on code that breaks the promise
too, so that a passing run says they can see.
"""

import ast
import tomllib
from pathlib import Path

import pytest

from tests.support.purity import (
    attribute_reads,
    calls_of,
    calls_out,
    imports_of,
    imports_under,
)

ROOT = Path(__file__).resolve().parents[3]
PACKAGES = {
    "sim": ROOT / "libs" / "sim",
    "dispatch": ROOT / "libs" / "dispatch",
    "eval": ROOT / "libs" / "eval",
}
"""The parts that must stay pure, by the name of the package under ``libs/``."""
DEPENDENCIES = {
    "sim": ["portev-domain"],
    "dispatch": ["portev-domain", "portev-sim"],
    "eval": ["portev-domain", "portev-sim"],
}
"""What each declares: the kernel nothing but the domain kernel; a policy and the evaluation
that and the kernel."""
MODULES_AT_LEAST = {"sim": 10, "dispatch": 3, "eval": 3}

# What the kernel may take from the standard library: what computes, and
# nothing that reaches a file, a socket, the clock, the environment or another
# process. Over the domain kernel it takes the queue (``heapq``) and the
# generator of random numbers (``random``), which computes when it is seeded.
PURE = frozenset(
    {
        "__future__",
        "collections",
        "dataclasses",
        "enum",
        "functools",
        "heapq",
        "itertools",
        "math",
        "operator",
        "random",
        "types",
        "typing",
    }
)
# The calls by which Python reaches outside, from whatever module they come.
REACHING_OUT = frozenset(
    {
        "breakpoint",
        "compile",
        "eval",
        "exec",
        "input",
        "open",
        "print",
        "__import__",
        # The clock of the machine and the entropy of the system.
        "perf_counter",
        "monotonic",
        "process_time",
        "time_ns",
        "SystemRandom",
        "urandom",
    }
)
# The parts of this system they may know: the domain kernel, the simulation kernel,
# and a policy or the evaluation its own package.
WITHIN = ("portev.domain", "portev.sim", "portev.dispatch", "portev.eval")


def modules(pure: str) -> list[Path]:
    return sorted((PACKAGES[pure] / "src" / "portev" / pure).glob("*.py"))


PURE_MODULES = [(pure, path) for pure in sorted(PACKAGES) for path in modules(pure)]
"""Every module of every pure part, with the part it belongs to."""
NAMED = [f"{pure}/{path.name}" for pure, path in PURE_MODULES]


def source_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("pure", sorted(PACKAGES))
def test_the_lookouts_look_where_the_modules_are(pure: str) -> None:
    # Otherwise every other test here would pass over no file at all.
    assert len(modules(pure)) >= MODULES_AT_LEAST[pure]
    assert (PACKAGES[pure] / "src" / "portev" / pure / "__init__.py") in modules(pure)


@pytest.mark.parametrize(("pure", "path"), PURE_MODULES, ids=NAMED)
def test_a_module_imports_only_what_is_pure(pure: str, path: Path) -> None:
    imports = imports_of(source_of(path))
    outside = sorted(name for name in imports if name not in PURE and name != "portev")

    assert outside == [], f"{path.name} imports {outside}"


@pytest.mark.parametrize(("pure", "path"), PURE_MODULES, ids=NAMED)
def test_a_module_calls_nothing_that_reaches_outside(pure: str, path: Path) -> None:
    assert calls_out(source_of(path), REACHING_OUT) == set()


@pytest.mark.parametrize(("pure", "path"), PURE_MODULES, ids=NAMED)
def test_a_module_takes_nothing_of_the_system_from_another_package(pure: str, path: Path) -> None:
    elsewhere = sorted(
        module
        for module in imports_under(source_of(path), "portev")
        if not module.startswith(WITHIN)
    )

    assert elsewhere == [], f"{path.name} imports {elsewhere}"


@pytest.mark.parametrize(("pure", "path"), PURE_MODULES, ids=NAMED)
def test_a_module_takes_its_chance_only_from_a_generator_that_was_given_a_seed(
    pure: str, path: Path
) -> None:
    """``random.Random()`` with nothing draws from the system, and no run could be made again.

    The only way into ``random`` is ``random.Random(seed)``: one attribute,
    and it is called with a seed. The state of a saved stream is put back into
    a generator made that way.
    """
    source = source_of(path)

    assert attribute_reads(source, "random") <= {"Random"}
    for call in calls_of(source, "random", "Random"):
        assert call.args, "random.Random is called without a seed"


@pytest.mark.parametrize("pure", sorted(PACKAGES))
def test_nothing_more_is_declared_than_the_pure_parts_need(pure: str) -> None:
    pyproject = PACKAGES[pure] / "pyproject.toml"
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]

    assert project["dependencies"] == DEPENDENCIES[pure]


# --- the lookouts are tried on code that breaks the promise ----------------------------------


def test_the_lookout_sees_an_import_that_is_not_pure() -> None:
    found = imports_of("import heapq\nimport random\nimport os\nfrom pathlib import Path")

    assert found == {"heapq", "random", "os", "pathlib"}
    assert "heapq" in PURE and "random" in PURE
    assert "os" not in PURE and "pathlib" not in PURE


def test_the_lookout_ignores_what_comes_from_the_kernels_own_package() -> None:
    assert imports_of("from ._json import mapping\nfrom . import engine") == set()


def test_the_lookout_sees_a_call_that_reaches_out() -> None:
    seen = calls_out(
        "open('a.json')\nprint(x)\ntime.perf_counter()\nrandom.SystemRandom().random()\n"
        "__import__('os')\nf.write(b'')",
        REACHING_OUT,
    )

    assert seen == {"SystemRandom", "__import__", "open", "perf_counter", "print"}


def test_the_lookout_leaves_alone_a_call_that_only_looks_like_one() -> None:
    assert (
        calls_out("opened.append(1)\nheapq.heappush(h, e)\nformat(x)\nproperty()", REACHING_OUT)
        == set()
    )


def test_the_lookout_sees_what_is_taken_from_another_package_of_the_system() -> None:
    found = imports_under(
        "import portev.contracts\nfrom portev.sim import SimEngine\n"
        "from portev.domain import Minutes\nfrom portev.persistence import models",
        "portev",
    )

    assert found == {
        "portev.contracts",
        "portev.sim",
        "portev.domain",
        "portev.persistence",
    }
    assert not "portev.contracts".startswith(WITHIN)
    assert "portev.domain".startswith(WITHIN)


def test_the_lookout_sees_a_generator_seedless() -> None:
    source = "g = random.Random()\nr = random.Random(0)\nx = random.random()"

    assert attribute_reads(source, "random") == {"Random", "random"}
    seeded = [call for call in calls_of(source, "random", "Random") if call.args]
    assert len(seeded) == 1
    assert ast.unparse(seeded[0]) == "random.Random(0)"
