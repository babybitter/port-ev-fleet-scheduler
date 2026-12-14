"""What a child process of the API runs: the worker on one end of a pipe.

The API starts a worker with ``multiprocessing`` in the ``spawn`` context and
names ``serve`` as the target of the child. A child started that way imports
nothing of what the parent has imported: it imports this module, which brings
in the kernels only once it serves. The API loads no kernel by naming the
target.

    context = multiprocessing.get_context("spawn")
    mine, theirs = context.Pipe()
    stop = context.Event()
    child = context.Process(target=serve, args=(theirs, stop))

The pipe ends when either side goes away. A worker whose API has died reads
the end of its pipe at its next step, or fails to write its next line, and
ends: no worker outlives the API that started it.
"""

from __future__ import annotations

import threading
from multiprocessing.connection import Connection
from typing import Protocol


class StopFlag(Protocol):
    """What the API raises to ask the worker to end its loop between two steps."""

    def is_set(self) -> bool: ...


def serve(connection: Connection, stop: StopFlag) -> None:
    """Answer the requests that come down ``connection`` until the pipe ends."""
    # Imported here and not above: the API names this function as the target of
    # the children it starts, and so imports this module, but is not to load
    # what only a child computes with.
    from portev.worker.serve import GONE, Worker

    said = threading.Lock()
    # The heartbeat is written from a thread of its own while a step is at it,
    # and two lines written at once over one pipe would interleave.

    def read(wait_s: float) -> str | None:
        # A pipe whose other end is gone is always ready to read, and reading
        # it says so by raising: that is what ends the loop.
        if not connection.poll(wait_s):
            return None
        return connection.recv()

    def write(line: str) -> None:
        with said:
            connection.send(line)

    try:
        Worker(read, write, stopping=stop.is_set).serve()
    except GONE:
        pass
    finally:
        connection.close()
