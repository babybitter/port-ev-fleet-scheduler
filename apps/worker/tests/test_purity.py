"""The worker is held to what it promises: no I/O of its own.

It reaches no database and no network, and imports nothing of the API. What
it reads and writes are the two ends it is given. The one file it opens is its
own source, to fingerprint the code it computes with (``identity.py``), and
the one other place it reaches outside is where the two ends are made: the
pipe to the API (``entry.py``) and the standard input and output
(``__main__.py``). The lookouts are tried on code that breaks the promise
too, so that a passing run says they can see.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.purity import calls_out, imports_of, imports_under

ROOT = Path(__file__).resolve().parents[3]
WORKER = ROOT / "apps" / "worker" / "src" / "portev" / "worker"
MODULES = sorted(WORKER.glob("*.py"))
NAMED = [path.name for path in MODULES]

OUTSIDE = (
    "portev.api",
    "portev.persistence",
    "fastapi",
    "starlette",
    "uvicorn",
    "psycopg",
    "sqlalchemy",
    "alembic",
    "httpx",
    "httpx2",
    "requests",
    "sqlite3",
    "redis",
    "aiohttp",
)
"""What would let the worker reach the API, a database or a network."""
REACHING = frozenset(
    {
        "open",
        "print",
        "input",
        "read_text",
        "read_bytes",
        "write",
        "write_text",
        "write_bytes",
        "readlines",
        "urlopen",
        "connect",
        "bind",
        "listen",
        "mkdir",
        "remove",
        "unlink",
        "poll",
        "recv",
        "send",
        "flush",
    }
)
"""The calls by which a module reaches a file, the console, a pipe or a network, from wherever."""
ALLOWED = {
    "identity.py": {"read_bytes"},
    "entry.py": {"poll", "recv", "send", "close"},
    "__main__.py": {"write", "flush"},
}
"""Where a module of the worker may call what reaches outside: its own source, and its two ends."""
THE_ENDS = ("poll", "recv", "send", "close", "write", "flush")


def source_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_lookouts_look_where_the_modules_are() -> None:
    # Otherwise every other test here would pass over no file at all.
    assert "__init__.py" in NAMED and "serve.py" in NAMED and "entry.py" in NAMED
    assert "__main__.py" in NAMED and "identity.py" in NAMED
    assert set(ALLOWED) <= set(NAMED)


@pytest.mark.parametrize("path", MODULES, ids=NAMED)
def test_a_module_imports_nothing_of_the_api_a_database_or_a_network(path: Path) -> None:
    source = source_of(path)
    found = imports_of(source) | imports_under(source, "portev")

    outside = sorted(name for name in found if name.startswith(OUTSIDE))

    assert outside == [], f"{path.name} imports {outside}"


@pytest.mark.parametrize("path", MODULES, ids=NAMED)
def test_a_module_calls_nothing_that_reaches_outside_but_at_its_own_ends(path: Path) -> None:
    reaching = calls_out(source_of(path), REACHING)

    assert reaching <= ALLOWED.get(path.name, set()), f"{path.name} calls {reaching}"


def test_the_worker_imports_nothing_of_the_api_or_a_database_when_it_is_made_to_compute() -> None:
    """Looked at in a process of its own, after the kernels were imported and a policy was asked."""
    code = (
        "import sys\n"
        "from portev.worker import entry, identity, projection, protocol, serve, session\n"
        "from portev.worker.__main__ import main\n"
        "identity.capabilities()\n"
        f"bad = sorted(name for name in sys.modules if name.startswith({OUTSIDE!r}))\n"
        "print(bad)\n"
    )

    # Do not inherit pytest-cov's subprocess instrumentation hook: coverage itself
    # imports sqlite3 on startup to record its data file, which would mask what the
    # worker module import graph actually loads.
    clean_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("COVERAGE_", "COV_CORE_"))
    }
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=clean_env,
        timeout=120,
        cwd=ROOT,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


# --- the lookouts are tried on code that breaks the promise -------------------------------------


def test_the_lookout_sees_an_import_of_the_api() -> None:
    source = (
        "from portev.api.app import create_app\n"
        "import portev.persistence\n"
        "from portev.worker import protocol"
    )
    found = imports_of(source) | imports_under(source, "portev")

    assert sorted(name for name in found if name.startswith(OUTSIDE)) == [
        "portev.api.app",
        "portev.persistence",
    ]


def test_the_lookout_sees_a_call_that_reaches_outside() -> None:
    assert calls_out("open('a.txt')\nprint(x)\npath.read_text()", REACHING) == {
        "open",
        "print",
        "read_text",
    }


def test_the_lookout_sees_a_pipe_written_to_and_leaves_alone_what_only_looks_like_it() -> None:
    assert calls_out("opened.append(1)\nwrites = 1\nflushed = False", REACHING) == set()
    assert calls_out("mine.poll(1.0)\nmine.recv()\nmine.send(line)", REACHING) == {
        "poll",
        "recv",
        "send",
    }
    assert calls_out("out.write(b'')\nout.flush()", REACHING) == {"write", "flush"}


def test_what_the_ends_are_allowed_is_no_more_than_the_pipe_and_the_console() -> None:
    allowed = set().union(*ALLOWED.values())

    assert "read_bytes" in allowed
    assert set(THE_ENDS) <= allowed
