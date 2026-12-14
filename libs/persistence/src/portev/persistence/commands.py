"""The command channel: commands to a run, kept for good and delivered once.

Ported from port-logic: ``Store.enqueue`` and ``Store.process_one`` of
``app/store.py``, and the thread of ``app/api.py`` that calls the second.

A command is written with the revision of the run its sender saw. It is kept in
``command`` and, unless it is refused on arrival, in ``command_outbox``. A loop
delivers it: the run is locked, its revision is looked at again, and the action
is carried out in the transaction that ends by saying the command was
acknowledged. So a command has one of three ends, and only one:

- ``acknowledged``: delivered, and the run is at its next revision;
- ``rejected``: refused on arrival or on delivery, and nothing was changed;
- ``failed``: delivery was tried three times and did not go through, and
  nothing was changed.

What goes wrong for no reason of the rules, such as the process dying while it
holds a command, leaves the command where it was: the transaction that held it
never ended, so it is queued as before, and it is delivered after the restart.
Delivery is therefore at least once, and a handler has to be safe to be called
again with a command it was called with already.

Done differently from port-logic: what an action does is not written here but
given to the channel, one handler per action; a command whose action has no
handler is refused on arrival, and so is a command to a run that has ended.
"""

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, insert, select, text, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from portev.persistence.decision import Command, CommandOutbox
from portev.persistence.runtime import SimRun

LOG = logging.getLogger("portev.commands")

# A run that has ended takes no more commands.
ENDED_RUN_STATUSES = ("finished", "failed", "cancelled")
# How many times the delivery of a command is tried before it is said to have
# failed. After a try that did not go through, the outbox waits the square of
# the number of tries, in seconds: one, then four.
ATTEMPTS = 3
FAILED_MESSAGE = (
    "Delivery failed after three attempts. Inspect the server logs; no automatic reissue."
)
# How the loop waits when nothing is due, and when the database did not answer.
IDLE_WAIT_S = 1.0
ERROR_WAIT_S = 2.0

type Source = Engine | Connection
"""What the channel works on: an engine, or a connection with no transaction open."""
type Row = Mapping[str, Any]


class NoSuchRun(LookupError):
    """No run has this id."""


class CommandConflict(ValueError):
    """The command id was used before, for a command with other content."""


class CommandRejected(Exception):
    """Why a command cannot be applied. The refusal is final and is kept with the command."""


@dataclass(frozen=True, slots=True)
class QueuedCommand:
    """A command on its way to the run, as it was asked for."""

    command_id: str
    run_id: str
    actor: str
    expected_revision: int
    action: str
    args: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Handler:
    """What becomes of one kind of command.

    ``deliver`` runs while the run is locked, in the transaction that ends by
    acknowledging the command. It may write through ``connection``: what it
    wrote is kept when it returns and undone when it raises. It returns what
    came of the command, to be kept with it. It is called again with a command
    it was called with already when the first call did not end in a commit, so
    it has to be safe to call twice.

    It raises :class:`CommandRejected` when the command cannot be applied after
    all, and anything else when the delivery did not go through.

    ``any_revision`` is for an action that is taken whatever revision the
    sender saw, such as stopping the run.
    """

    deliver: Callable[[Connection, QueuedCommand], Mapping[str, Any]]
    any_revision: bool = False


@dataclass(frozen=True, slots=True)
class Received:
    """What came of sending a command: the command, and whether it was new."""

    command: Row
    created: bool


@contextmanager
def _transaction(source: Source) -> Iterator[Connection]:
    """A transaction of its own: it ends with the block, and is undone when the block raises."""
    if isinstance(source, Engine):
        with source.connect() as connection, connection.begin():
            yield connection
    else:
        with source.begin():
            yield source


def _command(connection: Connection, command_id: str) -> Row | None:
    found = (
        connection.execute(select(Command).where(Command.command_id == command_id))
        .mappings()
        .first()
    )
    return dict(found) if found is not None else None


def _due() -> Select[Any]:
    """The next command to deliver, claimed so that no other loop takes it."""
    return (
        select(CommandOutbox)
        .where(CommandOutbox.status == "queued", CommandOutbox.available_at <= func.now())
        .order_by(CommandOutbox.outbox_id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )


def _wait_after(tries: int) -> Any:
    return func.now() + text(":tries * interval '1 second'").bindparams(tries=tries * tries)


class CommandChannel:
    """The queue of the commands and what delivers them.

    ``handlers`` is what the API can do, by action. A command is refused on
    arrival when its action is not among them.
    """

    def __init__(self, handlers: Mapping[str, Handler] | None = None) -> None:
        self._handlers: dict[str, Handler] = dict(handlers or {})

    @property
    def actions(self) -> tuple[str, ...]:
        """What the channel can do, in the order the handlers were given."""
        return tuple(self._handlers)

    def enqueue(
        self,
        source: Source,
        *,
        run_id: str,
        actor: str,
        command_id: str,
        expected_revision: int,
        action: str,
        args: Mapping[str, Any] | None = None,
    ) -> Received:
        """Keep a command that was sent to a run.

        The run is locked, so that commands sent together to one run are taken
        one after the other. A command id seen before is for the same command
        and only for it: sent again with the same content, the command is
        returned as it stands and nothing is written; sent with other content,
        it is refused. A command that names a revision the run has left behind
        is kept as rejected, and so is one that cannot be delivered.
        """
        payload = {"action": action, "args": dict(args or {})}
        try:
            with _transaction(source) as connection:
                run = self._locked_run(connection, run_id)
                if run is None:
                    raise NoSuchRun(run_id)
                existing = _command(connection, command_id)
                if existing is not None:
                    if (
                        existing["run_id"],
                        existing["actor"],
                        existing["expected_revision"],
                        existing["payload"],
                    ) != (run_id, actor, expected_revision, payload):
                        raise CommandConflict(command_id)
                    return Received(existing, created=False)

                refused = self._refusal(run, action, expected_revision)
                connection.execute(
                    insert(Command).values(
                        command_id=command_id,
                        run_id=run_id,
                        actor=actor,
                        expected_revision=expected_revision,
                        payload=payload,
                        status="rejected" if refused else "queued",
                        result={"error": refused} if refused else None,
                    )
                )
                if refused is None:
                    connection.execute(
                        insert(CommandOutbox).values(
                            command_id=command_id, status="queued", attempts=0
                        )
                    )
                return Received(_command(connection, command_id) or {}, created=True)
        except IntegrityError as error:
            # Another process wrote a command with this id in the meantime.
            raise CommandConflict(command_id) from error

    def process_one(self, source: Source) -> bool:
        """Deliver the next command that is due, if there is one; say whether there was.

        The row of the outbox is claimed for the transaction, and skipped by
        the loops of other processes while it is. The delivery runs in a
        savepoint: what it wrote is undone when it is refused or does not go
        through, while the refusal or the failed try is kept.
        """
        with _transaction(source) as connection:
            due = connection.execute(_due()).mappings().first()
            if due is None:
                return False
            outbox_id = due["outbox_id"]
            command = _command(connection, due["command_id"]) or {}
            try:
                with connection.begin_nested():
                    self._deliver(connection, command)
                    connection.execute(
                        update(CommandOutbox)
                        .where(CommandOutbox.outbox_id == outbox_id)
                        .values(status="delivered", attempts=CommandOutbox.attempts + 1)
                    )
            except CommandRejected as error:
                self._end(connection, command, "rejected", error=str(error))
                connection.execute(
                    update(CommandOutbox)
                    .where(CommandOutbox.outbox_id == outbox_id)
                    .values(status="rejected", last_error=str(error))
                )
            except Exception as error:
                LOG.exception("command %s could not be delivered", command["command_id"])
                tries = due["attempts"] + 1
                connection.execute(
                    update(CommandOutbox)
                    .where(CommandOutbox.outbox_id == outbox_id)
                    .values(
                        attempts=tries,
                        status="failed" if tries >= ATTEMPTS else "queued",
                        last_error=type(error).__name__,
                        available_at=_wait_after(tries),
                    )
                )
                if tries >= ATTEMPTS:
                    self._end(connection, command, "failed", error=FAILED_MESSAGE)
        return True

    def command(self, source: Source, command_id: str) -> Row | None:
        """The command with this id as it stands; None when there is none."""
        if isinstance(source, Engine):
            with source.connect() as connection:
                return _command(connection, command_id)
        return _command(source, command_id)

    def _refusal(self, run: Row, action: str, expected_revision: int) -> str | None:
        """Why a command is refused on arrival; None when it is taken."""
        handler = self._handlers.get(action)
        if handler is None:
            return f"The API cannot do {action!r}."
        if run["status"] in ENDED_RUN_STATUSES:
            return "The run has ended; it cannot take commands."
        if run["revision"] != expected_revision and not handler.any_revision:
            return "Stale revision. Refresh and retry."
        return None

    def _deliver(self, connection: Connection, command: Row) -> None:
        payload: dict[str, Any] = command["payload"]
        asked = QueuedCommand(
            command_id=command["command_id"],
            run_id=command["run_id"],
            actor=command["actor"],
            expected_revision=command["expected_revision"],
            action=payload["action"],
            args=payload.get("args", {}),
        )
        run = self._locked_run(connection, asked.run_id)
        if run is None:  # a command goes with its run; this cannot happen
            raise CommandRejected("The run no longer exists.")
        handler = self._handlers.get(asked.action)
        if handler is None:
            raise CommandRejected(f"The API cannot do {asked.action!r}.")
        if run["status"] in ENDED_RUN_STATUSES:
            raise CommandRejected("The run has ended; it cannot take commands.")
        if run["revision"] != asked.expected_revision and not handler.any_revision:
            raise CommandRejected(
                "The run changed before the command was delivered. Refresh and send it again."
            )

        # From here on the command is applied, and the run moves to its next
        # revision. The result says which it is, and whatever else the handler has to say.
        result = dict(handler.deliver(connection, asked))
        result["revision"] = run["revision"] + 1
        connection.execute(
            update(SimRun).where(SimRun.run_id == asked.run_id).values(revision=result["revision"])
        )
        self._end(connection, command, "acknowledged", **result)

    @staticmethod
    def _locked_run(connection: Connection, run_id: str) -> Row | None:
        found = (
            connection.execute(select(SimRun).where(SimRun.run_id == run_id).with_for_update())
            .mappings()
            .first()
        )
        return dict(found) if found is not None else None

    @staticmethod
    def _end(connection: Connection, command: Row, status: str, **result: Any) -> None:
        """Say that a command has reached one of its ends."""
        connection.execute(
            update(Command)
            .where(Command.command_id == command["command_id"])
            .values(status=status, result=result or None, updated_at=func.now())
        )


class CommandLoop:
    """Delivers the commands of the outbox in a thread of its own, until stopped.

    Ported from the ``worker`` thread of port-logic (``app/api.py``). Each
    cycle delivers one command. When nothing is due the loop waits to be woken
    by :meth:`wake`, and otherwise looks again after ``idle_wait_s``: a command
    whose next try is due, or one queued by another process, is picked up then.
    When the database does not answer, the outbox keeps what is queued, and the
    loop tries again after a while.
    """

    def __init__(
        self,
        engine: Engine,
        channel: CommandChannel,
        *,
        idle_wait_s: float = IDLE_WAIT_S,
        error_wait_s: float = ERROR_WAIT_S,
        on_delivered: Callable[[], None] | None = None,
    ) -> None:
        self._engine = engine
        self._channel = channel
        self._idle_wait_s = idle_wait_s
        self._error_wait_s = error_wait_s
        self._on_delivered = on_delivered
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        """True while the thread of the loop is delivering."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("the loop is started already")
        self._stopped.clear()
        self._thread = threading.Thread(target=self._run, name="portev-commands", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        """Ask the loop to look at the outbox now: call it after a command is queued."""
        self._wake.set()

    def stop(self) -> None:
        """Stop the loop, and wait for the cycle it is in to end."""
        self._stopped.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                delivered = self._channel.process_one(self._engine)
            except Exception:
                LOG.exception("the outbox could not be read; it is looked at again later")
                self._stopped.wait(self._error_wait_s)
                continue
            if delivered:
                if self._on_delivered is not None:
                    self._on_delivered()
                continue
            self._wake.wait(self._idle_wait_s)
            self._wake.clear()
