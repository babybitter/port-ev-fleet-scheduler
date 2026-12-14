"""Code, input data-pack, and dependency fingerprints for evaluation reproducibility."""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from portev.persistence.pack import DataPack, pack_hash

CORE_PACKAGES = (
    "portev.domain",
    "portev.sim",
    "portev.dispatch",
    "portev.eval",
    "portev.charging",
)


@dataclass(frozen=True, slots=True)
class EvaluationFingerprint:
    """Traceable code, dataset input, and dependency lock hashes."""

    code: str
    inputs: str
    deps: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def code_fingerprint(packages: Sequence[str] = CORE_PACKAGES) -> str:
    """Deterministic SHA-256 across the algorithm and simulation packages."""
    digest = hashlib.sha256()
    for package_name in packages:
        root = Path(str(importlib.import_module(package_name).__file__)).parent
        for path in sorted(root.rglob("*.py")):
            digest.update(path.relative_to(root).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def inputs_fingerprint(
    pack: DataPack | None = None, *, scenarios: Sequence[Any] | None = None
) -> str:
    """Deterministic SHA-256 of the data pack or custom scenario collection."""
    if pack is not None:
        return pack_hash(pack)
    digest = hashlib.sha256()
    digest.update(b"portev-scenarios-v1\n")
    if scenarios is not None:
        for item in scenarios:
            digest.update(
                json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
                    "utf-8"
                )
            )
            digest.update(b"\n")
    return digest.hexdigest()


def deps_fingerprint(lockfile: Path | None = None) -> str:
    """Short identifier of ``uv.lock`` when present."""
    candidate = lockfile or Path("uv.lock")
    if candidate.is_file():
        short = hashlib.sha256(candidate.read_bytes()).hexdigest()[:12]
        return f"uv.lock#{short}"
    return "uv.lock#none"


def build_fingerprint(
    *,
    pack: DataPack | None = None,
    scenarios: Sequence[Any] | None = None,
    lockfile: Path | None = None,
) -> EvaluationFingerprint:
    """Assemble full code, input, and dependency fingerprints."""
    return EvaluationFingerprint(
        code=code_fingerprint(),
        inputs=inputs_fingerprint(pack, scenarios=scenarios),
        deps=deps_fingerprint(lockfile),
    )
