"""The hash that identifies a data pack."""

import hashlib
import json
from typing import Any

from portev.persistence.pack.reader import DataPack

_FORMAT = b"portev pack 1\n"


def pack_hash(pack: DataPack) -> str:
    """SHA-256 of what the pack contains, as 64 lowercase hexadecimal characters.

    Taken over the manifest and then, file by file in the order of the manifest,
    over the columns and the rows exactly as the files spell them. Line endings
    and a byte-order mark are not part of it, so the same data has the same hash
    on every machine. The order of the rows is part of it; the order of the
    columns is not.
    """
    digest = hashlib.sha256()
    digest.update(_FORMAT)
    digest.update(_canonical(pack.manifest))
    for name in pack.files:
        table = pack.files[name]
        digest.update(_canonical({"file": name, "columns": sorted(table.columns)}))
        for cells in table.cells:
            digest.update(_canonical(cells))
    return digest.hexdigest()


def _canonical(value: Any) -> bytes:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return text.encode("utf-8") + b"\n"
