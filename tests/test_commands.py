"""The command channel on a real PostgreSQL, and the routes that carry it.

The roadmap asks three things of the channel, and each is shown here. A command
id names one command, so a command sent twice takes effect once. A command that
names a revision the run has left behind is rejected. A command whose delivery
was cut short, by the process dying or by its connection to the database
dropping, is delivered after the restart.

The handlers are of the tests: the API has none yet, and what an action does is
not for the channel to know. Each handler writes a row of its own for every
call, which is kept only when the delivery it was part of was kept, so that a
test can see whether what a handler wrote survived.
"""

import logging
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic, sleep
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import create_engine, delete, func, insert, select, text, update
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

import portev.persistence.models  # noqa: F401  (every table, for the migrations and the rows)
from portev.api.security import COOKIE_NAME
from portev.contracts import Command as Receipt
from portev.persistence import migrate
from portev.persistence.commands import (
    ATTEMPTS,
    FAILED_MESSAGE,
    CommandChannel,
    CommandConflict,
    CommandLoop,
    CommandRejected,
    Handler,
    NoSuchRun,
    QueuedCommand,
)
from portev.persistence.decision import Command, CommandOutbox, UserAction
from portev.persistence.master_data import Scenario
from portev.persistence.runtime import SimRun
from tests.support.api import app_on, error_of, request
from tests.support.schema import in_a_thread, rows_in, wait_until_a_writer_waits

RUN = "R-COMMANDS"
HASH = "a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3"
SCENARIO_ROW = {
    "scenario_id": "S-COMMANDS",
    "seed": 20261213,
    "load_regime": "normal",
    "shift_length_min": 480.0,
    "release_profile": "five_task_waves_for_normal; relative_times_are_synthetic",
    "generation_version": "1.0.0",
    "source_kind": "dataset",
    "pack_hash": None,
}
RUN_ROW = {
    "run_id": RUN,
    "scenario_id": "S-COMMANDS",
    "parent_run_id": None,
    "policy_id": "rolling_heuristic",
    "algorithm_version": "0.1.0",
    "config_version_id": None,
    "seed": 20261213,
    "status": "running",
    "sim_time_min": 121.6,
    "revision": 3,
    "speed": 8.0,
    "running": True,
    "input_hash": HASH,
    "code_fingerprint": "0" * 63 + "1",
}
# A command as it is sent: to the run above, against the revision it is at.
ASK: dict[str, Any] = {
    "run_id": RUN,
    "actor": "operator",
    "command_id": "C1",
    "expected_revision": 3,
    "action": "test.tick",
}
SENT = {"command_id": "C1", "expected_revision": 3, "action": "test.tick"}
SESSION = "/api/v1/session"
SEND = f"/api/v1/runs/{RUN}/commands"
READ = "/api/v1/commands/C1"

# Another process, as the API is: it delivers a command and dies before it can
# say so. Its work is in a transaction that never ends.
DIES_MID_DELIVERY = """
import sys, time
from sqlalchemy import create_engine, insert
from portev.persistence import models  # noqa: F401
from portev.persistence.commands import CommandChannel, Handler
from portev.persistence.decision import UserAction

engine = create_engine(sys.argv[1])


def deliver(connection, command):
    connection.execute(
        insert(UserAction).values(
            action_id="W-elsewhere", run_id=command.run_id, actor=command.actor,
            action="approve", target=command.command_id,
        )
    )
    print("delivered", flush=True)
    time.sleep(120)  # the process is killed here


CommandChannel({"test.tick": Handler(deliver)}).process_one(engine)
"""


@dataclass
class Effect:
    """A handler of the tests: what it was called with, and what it does when it is."""

    calls: list[QueuedCommand] = field(default_factory=list)
    # Why it refuses the command, and what it fails with when delivery does not go through.
    refuse: str | None = None
    fail: BaseException | None = None
    any_revision: bool = False

    def handler(self) -> Handler:
        def deliver(connection: Connection, command: QueuedCommand) -> dict[str, Any]:
            self.calls.append(command)
            connection.execute(
                insert(UserAction).values(
                    action_id=f"W-{command.command_id}-{len(self.calls)}",
                    run_id=command.run_id,
                    actor=command.actor,
                    action="approve",
                    target=command.command_id,
                )
            )
            if self.refuse is not None:
                raise CommandRejected(self.refuse)
            if self.fail is not None:
                raise self.fail
            return {"message": "done"}

        return Handler(deliver, any_revision=self.any_revision)


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """A database of this module's own, migrated, holding one scenario."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as connection:
        connection.execute(insert(Scenario).values(SCENARIO_ROW))
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def no_run_left(store: Engine) -> None:
    """Every test starts with no run: what a test commits stays until the module ends."""
    with store.begin() as connection:
        for table in (CommandOutbox, Command, SimRun):
            connection.execute(delete(table))


def asked(**changes: Any) -> dict[str, Any]:
    """A command as it is sent, with `changes`."""
    return ASK | changes


def ticking(effect: Effect) -> CommandChannel:
    """A channel that can do one action, through `effect`."""
    return CommandChannel({"test.tick": effect.handler()})


def a_run(store: Engine, run_id: str = RUN, *, status: str = "running", revision: int = 3) -> None:
    with store.begin() as connection:
        connection.execute(
            insert(SimRun).values(
                RUN_ROW | {"run_id": run_id, "status": status, "revision": revision}
            )
        )


def the_run(store: Engine) -> dict[str, Any]:
    with store.connect() as connection:
        return dict(connection.execute(select(SimRun)).mappings().one())


def stored(store: Engine, command_id: str = "C1") -> dict[str, Any]:
    """The command as it stands."""
    with store.connect() as connection:
        found = connection.execute(select(Command).where(Command.command_id == command_id))
        return dict(found.mappings().one())


def delivery(store: Engine, command_id: str = "C1") -> dict[str, Any]:
    """How the delivery of the command stands."""
    with store.connect() as connection:
        found = connection.execute(
            select(CommandOutbox).where(CommandOutbox.command_id == command_id)
        )
        return dict(found.mappings().one())


def kept(store: Engine) -> tuple[int, int, int]:
    """How many commands, deliveries and rows written by handlers are there."""
    with store.connect() as connection:
        return (
            connection.execute(select(func.count()).select_from(Command)).scalar_one(),
            connection.execute(select(func.count()).select_from(CommandOutbox)).scalar_one(),
            connection.execute(select(func.count()).select_from(UserAction)).scalar_one(),
        )


def make_due(store: Engine, command_id: str = "C1") -> None:
    """End the wait before the next try of a command."""
    with store.begin() as connection:
        connection.execute(
            update(CommandOutbox)
            .where(CommandOutbox.command_id == command_id)
            .values(available_at=func.now())
        )


def eventually(probe: Callable[[], object | None], within: float = 10.0) -> object:
    """Wait for `probe` to give something, and give it; fail when it never does."""
    deadline = monotonic() + within
    while monotonic() < deadline:
        found = probe()
        if found is not None:
            return found
        sleep(0.02)
    raise AssertionError("it did not happen in time")


def acknowledged(store: Engine) -> object:
    return "yes" if stored(store)["status"] == "acknowledged" else None


def address(store: Engine) -> str:
    """Where the database of the tests is, for an application."""
    return store.url.render_as_string(hide_password=False)


def without(field: str, body: dict[str, Any]) -> dict[str, Any]:
    """The body of a receipt without one of its fields."""
    return {key: value for key, value in body.items() if key != field}


def sent(app: FastAPI, **body: Any) -> Response:
    """A command as the page sends it: with a session and its token."""
    opened = request(app, "POST", SESSION, json={})
    return request(
        app,
        "POST",
        SEND,
        json=body,
        cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]},
        headers={"x-csrf-token": opened.json()["csrf_token"]},
    )


# --- a command is sent ----------------------------------------------------------------------


def test_a_command_is_kept_with_its_delivery_waiting_for_it(store: Engine) -> None:
    a_run(store)
    channel = ticking(Effect())

    received = channel.enqueue(store, **asked(args={"charger": "S003-C02"}))

    assert received.created is True
    assert stored(store) == {
        "command_id": "C1",
        "run_id": RUN,
        "actor": "operator",
        "expected_revision": 3,
        "payload": {"action": "test.tick", "args": {"charger": "S003-C02"}},
        "status": "queued",
        "result": None,
        "created_at": received.command["created_at"],
        "updated_at": received.command["updated_at"],
    }
    outbox = delivery(store)
    assert (outbox["status"], outbox["attempts"], outbox["last_error"]) == ("queued", 0, None)
    assert outbox["available_at"] <= datetime.now(UTC)


def test_the_same_command_sent_again_is_the_same_command_and_nothing_is_written(
    store: Engine,
) -> None:
    a_run(store)
    channel = ticking(Effect())
    channel.enqueue(store, **asked())

    again = channel.enqueue(store, **asked())

    assert again.created is False
    assert again.command == stored(store)
    assert kept(store) == (1, 1, 0)


@pytest.mark.parametrize(
    "changed",
    [{"args": {"charger": "S003-C01"}}, {"expected_revision": 2}, {"actor": "scenario_admin"}],
    ids=["args", "revision", "actor"],
)
def test_a_command_id_sent_with_other_content_is_refused(
    store: Engine, changed: dict[str, Any]
) -> None:
    a_run(store)
    channel = ticking(Effect())
    channel.enqueue(store, **asked())

    with pytest.raises(CommandConflict):
        channel.enqueue(store, **asked(**changed))

    assert stored(store)["expected_revision"] == 3
    assert stored(store)["payload"] == {"action": "test.tick", "args": {}}
    assert kept(store) == (1, 1, 0)


def test_a_command_id_names_one_command_among_all_runs(store: Engine) -> None:
    a_run(store)
    a_run(store, "R-OTHER")
    channel = ticking(Effect())
    channel.enqueue(store, **asked())

    with pytest.raises(CommandConflict):
        channel.enqueue(store, **asked(run_id="R-OTHER"))

    assert stored(store)["run_id"] == RUN
    assert kept(store) == (1, 1, 0)


def test_a_command_whose_revision_is_past_is_rejected_on_arrival(store: Engine) -> None:
    a_run(store, revision=4)
    channel = ticking(Effect())

    received = channel.enqueue(store, **asked(expected_revision=3))

    assert received.command["status"] == "rejected"
    assert stored(store)["result"] == {"error": "Stale revision. Refresh and retry."}
    assert kept(store) == (1, 0, 0)  # nothing is left to deliver
    assert the_run(store)["revision"] == 4


def test_an_action_taken_whatever_the_revision_may_name_one_that_is_past(
    store: Engine,
) -> None:
    a_run(store, revision=4)
    channel = ticking(Effect(any_revision=True))

    channel.enqueue(store, **asked(expected_revision=2))

    assert stored(store)["status"] == "queued"
    assert kept(store) == (1, 1, 0)


@pytest.mark.parametrize("status", ["finished", "failed", "cancelled"])
def test_a_command_to_a_run_that_has_ended_is_rejected(store: Engine, status: str) -> None:
    a_run(store, status=status)
    channel = ticking(Effect())

    channel.enqueue(store, **asked())

    assert stored(store)["status"] == "rejected"
    assert stored(store)["result"] == {"error": "The run has ended; it cannot take commands."}
    assert kept(store) == (1, 0, 0)


@pytest.mark.parametrize("status", ["created", "running", "paused"])
def test_a_command_to_a_run_that_goes_on_is_taken(store: Engine, status: str) -> None:
    a_run(store, status=status)
    channel = ticking(Effect())

    channel.enqueue(store, **asked())

    assert stored(store)["status"] == "queued"


def test_an_action_the_api_cannot_do_is_refused_on_arrival(store: Engine) -> None:
    a_run(store)
    channel = CommandChannel()  # the API can do nothing

    channel.enqueue(store, **asked())

    assert stored(store)["status"] == "rejected"
    assert stored(store)["result"] == {"error": "The API cannot do 'test.tick'."}
    assert kept(store) == (1, 0, 0)


def test_a_command_to_a_run_that_does_not_exist_raises_and_is_not_kept(
    store: Engine,
) -> None:
    channel = ticking(Effect())

    with pytest.raises(NoSuchRun):
        channel.enqueue(store, **asked())

    assert kept(store) == (0, 0, 0)


def test_commands_sent_together_to_one_run_are_taken_one_after_the_other(
    store: Engine,
) -> None:
    a_run(store)
    channel = ticking(Effect())
    with store.connect() as sender, sender.begin():
        # A sender that holds the run, as one does while it writes a command.
        sender.execute(select(SimRun).with_for_update())
        other = in_a_thread(lambda: channel.enqueue(store, **asked()))

        wait_until_a_writer_waits(store)
        assert other.alive  # it waits for the run to be let go
        assert rows_in(sender, "command") == 0

    other.ended()
    assert stored(store)["status"] == "queued"


# --- a command is delivered -----------------------------------------------------------------


def test_nothing_due_means_nothing_delivered(store: Engine) -> None:
    assert ticking(Effect()).process_one(store) is False


def test_a_command_is_delivered_and_the_run_moves_to_its_next_revision(
    store: Engine,
) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked(args={"charger": "S003-C02"}))

    assert channel.process_one(store) is True

    assert effect.calls == [
        QueuedCommand(
            command_id="C1",
            run_id=RUN,
            actor="operator",
            expected_revision=3,
            action="test.tick",
            args={"charger": "S003-C02"},
        )
    ]
    command = stored(store)
    assert command["status"] == "acknowledged"
    assert command["result"] == {"message": "done", "revision": 4}
    outbox = delivery(store)
    assert (outbox["status"], outbox["attempts"], outbox["last_error"]) == ("delivered", 1, None)
    assert the_run(store)["revision"] == 4
    assert kept(store) == (1, 1, 1)


def test_a_command_delivered_once_is_not_delivered_again_however_often_it_is_sent(
    store: Engine,
) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())
    assert channel.process_one(store) is True

    again = channel.enqueue(store, **asked())

    assert again.created is False
    assert again.command["status"] == "acknowledged"
    assert channel.process_one(store) is False
    assert len(effect.calls) == 1
    assert kept(store) == (1, 1, 1)
    assert the_run(store)["revision"] == 4


def test_a_command_rejected_on_arrival_stays_rejected_when_it_is_sent_again(
    store: Engine,
) -> None:
    # A client that wants to try again sends a command with another id.
    a_run(store, revision=4)
    channel = ticking(Effect())
    channel.enqueue(store, **asked(expected_revision=3))
    with store.begin() as connection:  # the run went back, as far as that goes
        connection.execute(update(SimRun).values(revision=3))

    again = channel.enqueue(store, **asked(expected_revision=3))

    assert again.created is False
    assert again.command["status"] == "rejected"
    assert kept(store) == (1, 0, 0)


def test_a_command_whose_run_changed_before_it_was_delivered_is_rejected(
    store: Engine,
) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())
    with store.begin() as connection:  # the run moved on meanwhile
        connection.execute(update(SimRun).values(revision=4))

    assert channel.process_one(store) is True

    assert effect.calls == []
    command = stored(store)
    assert command["status"] == "rejected"
    assert command["result"] == {
        "error": "The run changed before the command was delivered. Refresh and send it again."
    }
    outbox = delivery(store)
    assert outbox["status"] == "rejected"
    assert outbox["last_error"] == command["result"]["error"]
    assert the_run(store)["revision"] == 4
    assert kept(store) == (1, 1, 0)


def test_two_commands_written_against_one_revision_do_not_both_apply(store: Engine) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked(command_id="C1"))
    channel.enqueue(store, **asked(command_id="C2"))

    assert [channel.process_one(store) for _ in range(3)] == [True, True, False]

    assert [stored(store, name)["status"] for name in ("C1", "C2")] == [
        "acknowledged",
        "rejected",
    ]
    assert stored(store, "C2")["result"]["error"].startswith("The run changed before")
    assert [call.command_id for call in effect.calls] == ["C1"]
    assert the_run(store)["revision"] == 4


def test_a_handler_that_refuses_the_command_leaves_nothing_behind_but_the_refusal(
    store: Engine,
) -> None:
    effect = Effect(refuse="The charger is already out.")
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())

    assert channel.process_one(store) is True

    assert len(effect.calls) == 1
    command = stored(store)
    assert command["status"] == "rejected"
    assert command["result"] == {"error": "The charger is already out."}
    assert delivery(store)["status"] == "rejected"
    assert kept(store) == (1, 1, 0)  # what it wrote before it refused is undone
    assert the_run(store)["revision"] == 3


def test_a_delivery_that_did_not_go_through_is_tried_again_later_and_fails_after_three(
    store: Engine,
) -> None:
    effect = Effect(fail=RuntimeError("the worker is away"))
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())

    for tries in (1, 2):
        assert channel.process_one(store) is True
        outbox = delivery(store)
        assert (outbox["status"], outbox["attempts"], outbox["last_error"]) == (
            "queued",
            tries,
            "RuntimeError",
        )
        assert stored(store)["status"] == "queued"
        # The next try is waited for by the square of the number of tries, in seconds.
        wait = (outbox["available_at"] - datetime.now(UTC)).total_seconds()
        assert tries * tries - 0.5 <= wait <= tries * tries + 30
        assert channel.process_one(store) is False  # not yet
        make_due(store)

    assert channel.process_one(store) is True  # the third and last try

    outbox = delivery(store)
    assert (outbox["status"], outbox["attempts"]) == ("failed", ATTEMPTS)
    command = stored(store)
    assert command["status"] == "failed"
    assert command["result"] == {"error": FAILED_MESSAGE}
    assert channel.process_one(store) is False  # nothing is tried again
    assert len(effect.calls) == 3
    assert kept(store) == (1, 1, 0)
    assert the_run(store)["revision"] == 3


def test_a_command_is_not_delivered_before_its_time(store: Engine) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())
    with store.begin() as connection:
        connection.execute(
            update(CommandOutbox).values(available_at=func.now() + text("interval '1 hour'"))
        )

    assert channel.process_one(store) is False
    make_due(store)
    assert channel.process_one(store) is True
    assert stored(store)["status"] == "acknowledged"
    assert len(effect.calls) == 1


def test_commands_are_delivered_in_the_order_they_came_in(store: Engine) -> None:
    effect = Effect(any_revision=True)
    channel = ticking(effect)
    a_run(store)
    for command_id in ("C3", "C1", "C2"):  # sent in this order, whatever their ids say
        channel.enqueue(store, **asked(command_id=command_id))

    while channel.process_one(store):
        pass

    assert [call.command_id for call in effect.calls] == ["C3", "C1", "C2"]


def test_a_command_claimed_by_one_loop_is_left_alone_by_another(store: Engine) -> None:
    effect = Effect()
    channel = ticking(effect)
    a_run(store)
    channel.enqueue(store, **asked())

    with store.connect() as other_loop, other_loop.begin():
        other_loop.execute(
            select(CommandOutbox)
            .where(CommandOutbox.status == "queued")
            .with_for_update(skip_locked=True)
        ).all()
        assert channel.process_one(store) is False  # the other loop has it

    assert channel.process_one(store) is True
    assert len(effect.calls) == 1


def test_a_delivery_cut_short_by_the_process_dying_is_finished_after_the_restart(
    store: Engine,
) -> None:
    effect = Effect()
    a_run(store)
    ticking(effect).enqueue(store, **asked())
    lines: list[str] = []
    with subprocess.Popen(
        [sys.executable, "-c", DIES_MID_DELIVERY, address(store)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None and process.stderr is not None
        stdout, stderr = process.stdout, process.stderr
        in_a_thread(lambda: lines.extend(stdout))
        try:
            eventually(
                lambda: "yes" if any("delivered" in line for line in lines) else None, within=30
            )
        except AssertionError:
            pytest.fail(f"the other process did not get that far: {stderr.read()}")
        finally:
            process.kill()  # it holds the command, its work uncommitted

    # The work of the process that died went with its transaction, and the
    # command is queued as before: nothing says it was ever being delivered.
    assert kept(store) == (1, 1, 0)
    outbox = delivery(store)
    assert (outbox["status"], outbox["attempts"]) == ("queued", 0)

    # The restart: the command is delivered, once. The database may need a
    # moment to let go of the transaction of the dead process, so it is tried.
    restarted = ticking(effect)
    assert eventually(lambda: "yes" if restarted.process_one(store) else None) == "yes"
    assert stored(store)["status"] == "acknowledged"
    assert len(effect.calls) == 1
    assert kept(store) == (1, 1, 1)
    assert the_run(store)["revision"] == 4


def test_a_connection_that_drops_in_the_middle_of_a_delivery_leaves_the_command_queued(
    store: Engine,
) -> None:
    def drop(connection: Connection, command: QueuedCommand) -> dict[str, Any]:
        connection.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))
        return {}

    a_run(store)
    channel = CommandChannel({"test.tick": Handler(drop)})
    channel.enqueue(store, **asked())

    with pytest.raises(SQLAlchemyError):
        channel.process_one(store)

    outbox = delivery(store)
    assert (outbox["status"], outbox["attempts"]) == ("queued", 0)
    assert stored(store)["status"] == "queued"
    assert kept(store) == (1, 1, 0)
    assert ticking(Effect()).process_one(store) is True  # and it goes through afterwards


def test_the_loop_delivers_a_command_on_its_own_and_stops_when_asked(store: Engine) -> None:
    effect = Effect()
    channel = ticking(effect)
    loop = CommandLoop(store, channel)
    a_run(store)
    loop.start()
    try:
        assert loop.running
        channel.enqueue(store, **asked())
        loop.wake()
        eventually(lambda: acknowledged(store))
    finally:
        loop.stop()
    assert not loop.running
    assert len(effect.calls) == 1


def test_the_loop_looks_at_the_outbox_by_itself_and_needs_nobody_to_wake_it(
    store: Engine,
) -> None:
    effect = Effect()
    channel = ticking(effect)
    loop = CommandLoop(store, channel, idle_wait_s=0.05)
    a_run(store)
    loop.start()
    try:
        channel.enqueue(store, **asked())  # nobody tells the loop
        eventually(lambda: acknowledged(store))
    finally:
        loop.stop()
    assert len(effect.calls) == 1


def test_the_loop_goes_on_after_it_could_not_read_the_outbox(
    store: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    class Unreadable:
        """A channel whose outbox cannot be read the first two times."""

        reads = 0

        def process_one(self, engine: Engine) -> bool:
            Unreadable.reads += 1
            if Unreadable.reads <= 2:
                raise RuntimeError("the database is away")
            return False

    caplog.set_level(logging.ERROR, logger="portev.commands")
    loop = CommandLoop(
        store, cast("CommandChannel", Unreadable()), idle_wait_s=0.01, error_wait_s=0.01
    )
    loop.start()
    try:
        eventually(lambda: "yes" if Unreadable.reads > 2 else None)
    finally:
        loop.stop()
    assert not loop.running
    assert caplog.text.count("the outbox could not be read") == 2


# --- through the API ------------------------------------------------------------------------


def test_a_command_sent_through_the_api_comes_back_as_a_receipt_and_is_delivered(
    store: Engine,
) -> None:
    effect = Effect()
    app = app_on(address(store), handlers={"test.tick": effect.handler()})
    a_run(store)

    response = sent(app, **SENT)

    assert response.status_code == 201
    receipt = Receipt.model_validate(response.json())
    assert receipt.model_dump(exclude={"created_at", "updated_at"}) == {
        "command_id": "C1",
        "run_id": RUN,
        "actor": "operator",
        "expected_revision": 3,
        "action": "test.tick",
        "args": {},
        "status": "queued",
        "revision": None,
        "error": None,
    }

    app.state.channel.process_one(store)  # by hand: the application of the tests has no loop
    after = request(app, "GET", READ).json()
    before = response.json()
    assert without("updated_at", after) == without("updated_at", before) | {
        "status": "acknowledged",
        "revision": 4,
    }
    assert after["updated_at"] >= before["updated_at"]
    assert len(effect.calls) == 1


def test_the_same_command_sent_again_through_the_api_gets_the_same_receipt_with_200(
    store: Engine,
) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})
    a_run(store)

    first = sent(app, **SENT)
    app.state.channel.process_one(store)
    again = sent(app, **SENT)

    assert first.status_code == 201
    assert again.status_code == 200
    assert Receipt.model_validate(again.json()).status == "acknowledged"
    assert kept(store) == (1, 1, 1)


def test_a_command_id_reused_for_other_content_is_409_in_the_shape_of_the_contract(
    store: Engine,
) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})
    a_run(store)
    sent(app, **SENT)

    response = sent(app, **(SENT | {"expected_revision": 4}))

    assert response.status_code == 409
    assert error_of(response)["code"] == "conflict"
    assert stored(store)["expected_revision"] == 3


def test_a_command_to_a_run_that_does_not_exist_is_404(store: Engine) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})

    response = sent(app, **SENT)

    assert response.status_code == 404
    assert error_of(response)["code"] == "not_found"


def test_a_command_whose_revision_is_past_comes_back_rejected(store: Engine) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})
    a_run(store, revision=4)

    response = sent(app, **SENT)

    assert response.status_code == 201
    receipt = Receipt.model_validate(response.json())
    assert (receipt.status, receipt.error, receipt.revision) == (
        "rejected",
        "Stale revision. Refresh and retry.",
        None,
    )


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"expected_revision": 3, "action": "test.tick"}, ["command_id"]),
        ({"command_id": "C1", "expected_revision": 3, "action": "tick"}, ["action"]),
        (
            {"command_id": "C1", "expected_revision": -1, "action": "test.tick"},
            ["expected_revision"],
        ),
        ({"command_id": "C1", "expected_revision": 3, "action": "test.tick", "why": "x"}, ["why"]),
    ],
    ids=["no id", "not an action", "negative revision", "unknown field"],
)
def test_a_request_that_fits_no_command_is_422_and_names_what_is_wrong_with_it(
    store: Engine, body: dict[str, Any], fields: list[str]
) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})
    a_run(store)

    response = sent(app, **body)

    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "validation_error"
    assert sorted(detail["field"] for detail in error["details"]) == fields
    assert kept(store) == (0, 0, 0)


def test_reading_a_command_that_does_not_exist_is_404(store: Engine) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})

    response = request(app, "GET", READ)

    assert response.status_code == 404
    assert error_of(response)["code"] == "not_found"


def test_a_command_sent_without_a_session_is_refused_before_the_route_sees_it(
    store: Engine,
) -> None:
    app = app_on(address(store), handlers={"test.tick": Effect().handler()})

    response = request(app, "POST", SEND, json=SENT)

    assert response.status_code == 401
    assert error_of(response)["code"] == "session_required"
    assert kept(store) == (0, 0, 0)


def test_the_loop_of_the_api_delivers_what_the_api_is_sent(store: Engine) -> None:
    effect = Effect()
    app = app_on(address(store), handlers={"test.tick": effect.handler()}, deliver_commands=True)
    a_run(store)
    with TestClient(app) as page:
        opened = page.post(SESSION, json={})
        response = page.post(SEND, json=SENT, headers={"x-csrf-token": opened.json()["csrf_token"]})
        assert response.status_code == 201

        eventually(lambda: acknowledged(store))
        assert page.get(READ).json()["status"] == "acknowledged"

    assert len(effect.calls) == 1
    assert not app.state.command_loop.running
