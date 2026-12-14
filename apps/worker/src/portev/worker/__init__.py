"""The simulation worker process.

The worker is where a shift is computed. The API does not compute: it keeps a
request as a job, hands the job to a worker process, and keeps what the worker
hands back. Between them are lines of JSON, one message to a line, in both the
shape and the words of the contracts (``worker-request.v1.json`` and
``worker-reply.v1.json``), so that the same worker serves over a pipe to a
child process, over its standard input and output, and later over HTTP or gRPC.

The worker does no I/O of its own. It reaches no database and no network and
imports nothing of the API; what it reads and writes are the two ends it is
given (``serve.py``), and the one kind of file it opens is its own source, to
fingerprint the code it computes with (``identity.py``).

    from portev.worker.serve import Worker

    worker = Worker(read, write)        # read waits for a line, write sends one
    worker.serve()                      # until it is told to shut down

``python -m portev.worker`` runs the same worker over its standard input and
output, a line to a message. ``portev.worker.entry.serve`` is what the API's
child processes run.

This module imports nothing else on purpose: the API names ``entry.serve`` as
the target of a child process it spawns, and so has to import this package,
but not through it the kernels that only the child computes with.
"""
