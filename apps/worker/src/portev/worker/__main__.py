"""Run the worker over its standard input and output.

    python -m portev.worker

A request is a line on the standard input and a reply a line on the standard
output, each one message of the contracts. Nothing else is written to the
standard output, so that whoever started the process reads it as the protocol;
what the worker has to say for itself goes to the standard error.

The end of the input is a request to shut down: a file of requests may be
piped in whole (``python -m portev.worker < requests.jsonl``), and every
request in it is answered before the worker ends. That is other than the pipe
to the API (``entry.py``), where the end of what is read means the API is
gone, and the worker ends at once.

The input is read from a thread of its own, because the worker has to keep
looking at it while it waits for an acknowledgement, and has to beat between
two steps of a long advance.
"""

from __future__ import annotations

import contextlib
import queue
import sys
import threading
from collections.abc import Iterator

THE_END = None
"""What the thread reading the input puts on the queue when there is no more to read."""
ASKED_BY_THE_END = "stdin"
"""The name of the request to shut down that the end of the input makes."""


def main() -> int:
    """Serve until the input ends and all that it asked is answered.

    Returns what the process exits with.
    """
    from portev.contracts import WorkerShutdown
    from portev.worker import protocol
    from portev.worker.serve import GONE, Worker

    lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=_pump, args=(lines, _lines_of_input()), daemon=True).start()
    ended = False

    def read(wait_s: float) -> str | None:
        nonlocal ended
        if ended:
            return None
        try:
            line = lines.get(timeout=wait_s)
        except queue.Empty:
            return None
        if line is THE_END:
            # The end of the input comes after every line of it, so all that
            # was asked has been read by now.
            ended = True
            return protocol.line_of(
                WorkerShutdown(request_id=ASKED_BY_THE_END, op="worker.shutdown")
            )
        return line

    def write(line: str) -> None:
        out = sys.stdout.buffer
        out.write(line.encode("utf-8"))
        out.write(b"\n")
        out.flush()

    with contextlib.suppress(*GONE):
        Worker(read, write).serve()
    return 0


def _lines_of_input() -> Iterator[str]:
    """The lines of the standard input, as they come, without their ends."""
    for raw in sys.stdin.buffer:
        yield raw.decode("utf-8").rstrip("\r\n")


def _pump(lines: queue.Queue[str | None], source: Iterator[str]) -> None:
    """Put every line of `source` on `lines`, and the end of it after the last."""
    try:
        for line in source:
            lines.put(line)
    except (OSError, ValueError):
        # The input was closed under the read: its end, a little early.
        pass
    finally:
        lines.put(THE_END)


if __name__ == "__main__":
    sys.exit(main())
