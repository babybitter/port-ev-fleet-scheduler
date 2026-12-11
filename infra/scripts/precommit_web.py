"""Run the Node-side formatter and linter on staged files for the pre-commit framework.

One hook manager drives the whole repository. It is the Python ``pre-commit``
framework, so the Node tools are reached through pnpm, which guarantees the
versions pinned in ``web/package.json`` instead of whatever is installed globally.

Usage::

    python infra/scripts/precommit_web.py {format|lint}

Exit status 1 means a file was changed by formatting or failed linting and the
staging area needs to be refreshed before committing again. Exit status 2 means
the frontend toolchain is not installed.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = "web"
# ESLint applies to the single frontend package; its configuration lives in web/.
WEB_PREFIX = f"{WEB}/"
# Types written by the contract generator are checked by tsc and never edited.
GENERATED_WEB_SOURCES = "web/src/shared/api/generated/"
ESLINT_SUFFIXES = frozenset({".js", ".jsx", ".ts", ".tsx"})
PRETTIER_SUFFIXES = ESLINT_SUFFIXES | {".css", ".json", ".jsonc", ".html", ".md", ".yaml", ".yml"}


def staged_files(suffixes: frozenset[str]) -> list[str]:
    """Return staged, existing files with one of ``suffixes``, as repo-relative POSIX paths."""
    listing = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=ACMR", "-z", "--cached"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    names = (raw.decode("utf-8").replace("\\", "/") for raw in listing.stdout.split(b"\0") if raw)
    return [name for name in names if Path(name).suffix in suffixes and (ROOT / name).is_file()]


def pnpm(*args: str) -> int:
    """Run pnpm from the repository root and return its exit status."""
    executable = shutil.which("pnpm")
    if executable is None or not (ROOT / WEB / "node_modules").is_dir():
        print(
            "The frontend toolchain is not installed; run `bash infra/scripts/bootstrap.sh` first.",
            file=sys.stderr,
        )
        return 2
    return subprocess.run(args=[executable, *args], cwd=ROOT, check=False).returncode


def run_on_staged(
    label: str,
    files: Sequence[str],
    build_args: Callable[[list[str]], list[str]],
) -> int:
    """Run a tool on ``files`` and fail if it changed any of them."""
    if not files:
        return 0
    before = {name: (ROOT / name).read_bytes() for name in files}
    if pnpm(*build_args(list(files))) != 0:
        return 1
    changed = [name for name, content in before.items() if (ROOT / name).read_bytes() != content]
    if changed:
        print(f"{label} reformatted {len(changed)} file(s). Review them, then `git add` again:")
        for name in changed:
            print(f"  {name}")
        return 1
    return 0


def format_staged() -> int:
    files = staged_files(PRETTIER_SUFFIXES)
    return run_on_staged(
        "prettier", files, lambda paths: ["exec", "prettier", "--write", "--ignore-unknown", *paths]
    )


def lint_staged() -> int:
    files = [
        name
        for name in staged_files(ESLINT_SUFFIXES)
        if name.startswith(WEB_PREFIX) and not name.startswith(GENERATED_WEB_SOURCES)
    ]
    # pnpm runs with web/ as its working directory, so paths are relative to it.
    relative = [name.removeprefix(WEB_PREFIX) for name in files]
    return run_on_staged(
        "eslint", files, lambda _: ["--dir", WEB, "exec", "eslint", "--fix", *relative]
    )


def main(argv: list[str]) -> int:
    actions = {"format": format_staged, "lint": lint_staged}
    if len(argv) != 2 or argv[1] not in actions:
        print(__doc__, file=sys.stderr)
        return 2
    return actions[argv[1]]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
