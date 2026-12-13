"""The command routes: sending a command to a run, and reading what came of it.

A page changes nothing by itself. It sends a command to a run, with an id it
made and the revision of the run it saw, and reads the receipt until the
command has reached one of its ends. What becomes of the command is decided by
the channel (``portev.persistence.commands``); these routes only carry it.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.contracts import Command as CommandResponse
from portev.contracts import CommandRequest
from portev.persistence.commands import CommandChannel, CommandConflict, NoSuchRun, Row

commands_router = APIRouter(tags=["commands"])


def receipt_of(command: Row) -> CommandResponse:
    """The command as the client reads it.

    What came of it is one of two things, the revision the run reached or the
    reason it was refused, and the receipt gives each its own field.
    """
    payload: dict[str, Any] = command["payload"]
    result: dict[str, Any] = command["result"] or {}
    return CommandResponse.model_validate(
        {
            "command_id": command["command_id"],
            "run_id": command["run_id"],
            "actor": command["actor"],
            "expected_revision": command["expected_revision"],
            "action": payload["action"],
            "args": payload.get("args", {}),
            "status": command["status"],
            "revision": result.get("revision"),
            "error": result.get("error"),
            "created_at": command["created_at"],
            "updated_at": command["updated_at"],
        }
    )


@commands_router.post(
    "/runs/{run_id}/commands",
    status_code=status.HTTP_201_CREATED,
    response_model=CommandResponse,
    responses={
        200: {
            "model": CommandResponse,
            "description": (
                "The command was sent before with the same content: nothing was "
                "written or delivered again, and this is the command already kept."
            ),
        },
        **error_responses(404, 409, 422),
    },
    summary="Send a command to a run",
    description=(
        "Keeps a command for a run and returns its receipt. The status is 201 "
        "when the command is new and 200 when `command_id` was sent before with "
        "the same content: nothing is then written or delivered a second time, "
        "and the receipt is the one of the command already kept. The same "
        "`command_id` with other content is refused with 409. "
        "A command is refused, with a receipt whose status is `rejected`, when "
        "the run is no longer at `expected_revision`, when the run has ended, "
        "or when the API cannot do the action. A command that is taken is "
        "delivered by the API itself: read the receipt again until its status "
        "is no longer `queued`."
    ),
)
def send_command(
    run_id: str,
    body: CommandRequest,
    request: Request,
    response: Response,
    session: Annotated[Session, Depends(require_session)],
) -> CommandResponse:
    channel: CommandChannel = request.app.state.channel
    try:
        received = channel.enqueue(
            request.app.state.engine,
            run_id=run_id,
            actor=session.role,
            command_id=body.command_id,
            expected_revision=body.expected_revision,
            action=body.action,
            args=body.args,
        )
    except NoSuchRun as error:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.") from error
    except CommandConflict as error:
        raise ApiError(
            409,
            "conflict",
            f"The command id {body.command_id!r} was sent before for a different command.",
        ) from error

    if received.created:
        request.app.state.command_loop.wake()
    else:
        response.status_code = status.HTTP_200_OK
    return receipt_of(received.command)


@commands_router.get(
    "/commands/{command_id}",
    response_model=CommandResponse,
    responses=error_responses(404, 422),
    summary="Read what came of a command",
    description=(
        "The receipt of a command: what was asked for, and whether it is "
        "queued, acknowledged, rejected or failed."
    ),
)
def read_command(command_id: str, request: Request) -> CommandResponse:
    channel: CommandChannel = request.app.state.channel
    found = channel.command(request.app.state.engine, command_id)
    if found is None:
        raise ApiError(404, "not_found", f"There is no command {command_id!r}.")
    return receipt_of(found)
