"""Versioned cross-boundary data contracts.

Every model here is generated from the JSON Schema under ``contracts/`` by
``uv run python contracts/generate.py``. The modules under ``generated`` are
rewritten on each run of the generator; import their names from here.

The two charging contracts keep the short names of the design document
(``Vehicle``, ``Station``, ``Charger``, ...), which would collide with the ones
of the scenario, so only their roots are exported. Reach their parts through the
module::

    from portev.contracts.generated import charging_problem_v1
    vehicle = charging_problem_v1.Vehicle(vehicle_id="S003-V01", ...)
"""

from collections.abc import Iterable
from typing import Annotated

from pydantic import Field, TypeAdapter

from portev.contracts.generated.accepted_v1 import Accepted
from portev.contracts.generated.advance_request_v1 import AdvanceRequest
from portev.contracts.generated.capabilities_v1 import Capabilities, Limits, Policy
from portev.contracts.generated.charging_plan_v1 import ChargingPlan
from portev.contracts.generated.charging_problem_v1 import ChargingProblem
from portev.contracts.generated.command_request_v1 import CommandRequest
from portev.contracts.generated.command_v1 import Command
from portev.contracts.generated.config_v1 import (
    ObjectiveWeightsConfig,
    ObjectiveWeightsPayload,
    SolverConfig,
    SolverPayload,
)
from portev.contracts.generated.error_v1 import ErrorBody, ErrorDetail, ErrorResponse
from portev.contracts.generated.event_catalog import (
    EVENT_CATALOG_VERSION,
    EVENT_CATEGORIES,
    EVENT_INFO,
    EVENT_TYPES,
    EventTypeInfo,
)
from portev.contracts.generated.event_page_v1 import EventEnvelope as PagedEvent
from portev.contracts.generated.event_page_v1 import EventPage
from portev.contracts.generated.job_v1 import Job, JobError
from portev.contracts.generated.kpi_summary_v1 import KpiSummary, ReplanLatency
from portev.contracts.generated.kpi_task_result_v1 import KpiTaskResult
from portev.contracts.generated.run_request_v1 import RunRequest
from portev.contracts.generated.run_v1 import Run
from portev.contracts.generated.scenario_v1 import (
    Charger,
    DataQualityCase,
    Disturbance,
    Edge,
    Node,
    Scenario,
    Station,
    TariffPeriod,
    Task,
    TravelLeg,
    Vehicle,
)
from portev.contracts.generated.session_request_v1 import SessionRequest
from portev.contracts.generated.session_v1 import Session
from portev.contracts.generated.sim_event_v1 import (
    ChargeCancelledEvent,
    ChargeCancelledPayload,
    ChargeEndedEvent,
    ChargeEndedPayload,
    ChargeQueuedEvent,
    ChargeQueuedPayload,
    ChargerOutageEvent,
    ChargerOutagePayload,
    ChargerRestoredEvent,
    ChargerRestoredPayload,
    ChargerStaleEvent,
    ChargerStalePayload,
    ChargeStartedEvent,
    ChargeStartedPayload,
    DisturbanceAppliedEvent,
    DisturbanceExpiredEvent,
    DisturbanceInjectedEvent,
    DisturbancePayload,
    PlanApprovedEvent,
    PlanDecidedPayload,
    PlanProposedEvent,
    PlanProposedPayload,
    PlanRejectedEvent,
    PlanSupersededEvent,
    QualityDeduplicatedEvent,
    QualityPayload,
    QualityQuarantinedEvent,
    QualityStaleEvent,
    RunFinishedEvent,
    RunPausedEvent,
    RunPayload,
    RunResumedEvent,
    RunStartedEvent,
    SocCriticalEvent,
    SocCriticalPayload,
    SocInvalidEvent,
    SocInvalidPayload,
    SocLowEvent,
    SocLowPayload,
    TaskAssignedEvent,
    TaskAssignedPayload,
    TaskCompletedEvent,
    TaskCompletedPayload,
    TaskReleasedEvent,
    TaskReleasedPayload,
    TaskStartedEvent,
    TaskStartedPayload,
    TaskUnassignedEvent,
    TaskUnassignedPayload,
    VehicleArrivedEvent,
    VehicleArrivedPayload,
    VehicleDelayedEvent,
    VehicleDelayedPayload,
    VehicleDepartedEvent,
    VehicleDepartedPayload,
    VehicleIdleEvent,
    VehicleIdlePayload,
)
from portev.contracts.generated.snapshot_v1 import Snapshot
from portev.contracts.generated.worker_reply_v1 import (
    ActionRecord,
    Batch,
    CandidateRecord,
    CapabilitiesReply,
    DecisionRecord,
    EventEnvelope,
    Heartbeat,
    ObservationReceiptRecord,
    Refused,
    ReservationRecord,
    TaskStateRecord,
    VehicleStateRecord,
)
from portev.contracts.generated.worker_request_v1 import (
    BatchAck,
    RunAdvance,
    RunCancel,
    RunInject,
    RunLoad,
    RunObserve,
    RunSnapshot,
    WorkerCapabilities,
    WorkerShutdown,
)
from portev.contracts.generated.ws_frame_v1 import (
    EventEnvelope as WsEventEnvelope,
)
from portev.contracts.generated.ws_frame_v1 import (
    EventsFrame,
    HelloFrame,
    PongFrame,
    SnapshotFrame,
    StatsFrame,
    WsErrorFrame,
)
from portev.contracts.generated.ws_request_v1 import (
    PingRequest,
    SubscribeRequest,
    UnsubscribeRequest,
)

# The root of a schema whose variants differ by one field is a union told apart
# by that field. Pydantic then reads the field and validates against exactly one
# member, instead of trying every member and reporting all of their errors.
SimEvent = Annotated[
    RunStartedEvent
    | RunPausedEvent
    | RunResumedEvent
    | RunFinishedEvent
    | TaskReleasedEvent
    | TaskAssignedEvent
    | TaskStartedEvent
    | TaskCompletedEvent
    | TaskUnassignedEvent
    | VehicleDepartedEvent
    | VehicleArrivedEvent
    | VehicleIdleEvent
    | VehicleDelayedEvent
    | ChargeQueuedEvent
    | ChargeStartedEvent
    | ChargeEndedEvent
    | ChargeCancelledEvent
    | ChargerOutageEvent
    | ChargerRestoredEvent
    | ChargerStaleEvent
    | SocLowEvent
    | SocCriticalEvent
    | SocInvalidEvent
    | DisturbanceInjectedEvent
    | DisturbanceAppliedEvent
    | DisturbanceExpiredEvent
    | QualityQuarantinedEvent
    | QualityDeduplicatedEvent
    | QualityStaleEvent
    | PlanProposedEvent
    | PlanApprovedEvent
    | PlanRejectedEvent
    | PlanSupersededEvent,
    Field(discriminator="type"),
]
"""An event of the catalog, told apart by ``type``. Parse with :func:`parse_event`."""

ConfigVersion = Annotated[ObjectiveWeightsConfig | SolverConfig, Field(discriminator="kind")]
"""A configuration profile, told apart by ``kind``. Parse with :func:`parse_config_version`."""

WorkerRequest = Annotated[
    RunLoad
    | RunAdvance
    | RunInject
    | RunObserve
    | RunCancel
    | RunSnapshot
    | BatchAck
    | WorkerCapabilities
    | WorkerShutdown,
    Field(discriminator="op"),
]
"""What the API asks of a simulation worker, told apart by ``op``.

Parse with :func:`parse_worker_request`.
"""

WorkerReply = Annotated[
    Batch | Refused | CapabilitiesReply | Heartbeat, Field(discriminator="kind")
]
"""What a simulation worker answers, told apart by ``kind``.

Parse with :func:`parse_worker_reply`.
"""

WsRequest = Annotated[
    PingRequest | SubscribeRequest | UnsubscribeRequest, Field(discriminator="op")
]
"""What a WebSocket client sends to ``/ws``, told apart by ``op``.

Parse with :func:`parse_ws_request`.
"""

WsFrame = Annotated[
    HelloFrame | PongFrame | SnapshotFrame | EventsFrame | StatsFrame | WsErrorFrame,
    Field(discriminator="type"),
]
"""What the API sends to a WebSocket client, told apart by ``type``.

Parse with :func:`parse_ws_frame`.
"""

_EVENTS: TypeAdapter[SimEvent] = TypeAdapter(SimEvent)
_CONFIG_VERSIONS: TypeAdapter[ConfigVersion] = TypeAdapter(ConfigVersion)
_WORKER_REQUESTS: TypeAdapter[WorkerRequest] = TypeAdapter(WorkerRequest)
_WORKER_REPLIES: TypeAdapter[WorkerReply] = TypeAdapter(WorkerReply)
_WS_REQUESTS: TypeAdapter[WsRequest] = TypeAdapter(WsRequest)
_WS_FRAMES: TypeAdapter[WsFrame] = TypeAdapter(WsFrame)


def parse_event(data: object) -> SimEvent:
    """Validate one event coming from the simulation worker, the database or a client."""
    return _EVENTS.validate_python(data)


def parse_config_version(data: object) -> ConfigVersion:
    """Validate one configuration profile as stored or as submitted."""
    return _CONFIG_VERSIONS.validate_python(data)


def parse_worker_request(data: object) -> WorkerRequest:
    """Validate one request as the API sends it to a simulation worker."""
    return _WORKER_REQUESTS.validate_python(data)


def parse_worker_reply(data: object) -> WorkerReply:
    """Validate one reply as a simulation worker sends it to the API."""
    return _WORKER_REPLIES.validate_python(data)


def parse_ws_request(data: object) -> WsRequest:
    """Validate one WebSocket message sent by a client."""
    return _WS_REQUESTS.validate_python(data)


def parse_ws_frame(data: object) -> WsFrame:
    """Validate one WebSocket frame sent by the server."""
    return _WS_FRAMES.validate_python(data)


def the_events(envelopes: Iterable[EventEnvelope]) -> list[SimEvent]:
    """The events of a batch or a page, each checked against the event contract.

    A message names the five fields of an event and leaves the payload to the
    event contract; this is where that contract is applied.
    """
    return [parse_event(event.model_dump()) for event in envelopes]


def the_capabilities(reply: CapabilitiesReply) -> Capabilities:
    """What a worker said of itself, as the API tells it to clients."""
    return Capabilities.model_validate(reply.model_dump(exclude={"kind", "request_id"}))


__all__ = [
    "EVENT_CATALOG_VERSION",
    "EVENT_CATEGORIES",
    "EVENT_INFO",
    "EVENT_TYPES",
    "Accepted",
    "ActionRecord",
    "AdvanceRequest",
    "Batch",
    "BatchAck",
    "CandidateRecord",
    "Capabilities",
    "CapabilitiesReply",
    "ChargeCancelledEvent",
    "ChargeCancelledPayload",
    "ChargeEndedEvent",
    "ChargeEndedPayload",
    "ChargeQueuedEvent",
    "ChargeQueuedPayload",
    "ChargeStartedEvent",
    "ChargeStartedPayload",
    "Charger",
    "ChargerOutageEvent",
    "ChargerOutagePayload",
    "ChargerRestoredEvent",
    "ChargerRestoredPayload",
    "ChargerStaleEvent",
    "ChargerStalePayload",
    "ChargingPlan",
    "ChargingProblem",
    "Command",
    "CommandRequest",
    "ConfigVersion",
    "DataQualityCase",
    "DecisionRecord",
    "Disturbance",
    "DisturbanceAppliedEvent",
    "DisturbanceExpiredEvent",
    "DisturbanceInjectedEvent",
    "DisturbancePayload",
    "Edge",
    "ErrorBody",
    "ErrorDetail",
    "ErrorResponse",
    "EventEnvelope",
    "EventPage",
    "EventTypeInfo",
    "EventsFrame",
    "Heartbeat",
    "HelloFrame",
    "Job",
    "JobError",
    "KpiSummary",
    "KpiTaskResult",
    "Limits",
    "Node",
    "ObjectiveWeightsConfig",
    "ObjectiveWeightsPayload",
    "ObservationReceiptRecord",
    "PagedEvent",
    "PingRequest",
    "PlanApprovedEvent",
    "PlanDecidedPayload",
    "PlanProposedEvent",
    "PlanProposedPayload",
    "PlanRejectedEvent",
    "PlanSupersededEvent",
    "Policy",
    "PongFrame",
    "QualityDeduplicatedEvent",
    "QualityPayload",
    "QualityQuarantinedEvent",
    "QualityStaleEvent",
    "Refused",
    "ReplanLatency",
    "ReservationRecord",
    "Run",
    "RunAdvance",
    "RunCancel",
    "RunFinishedEvent",
    "RunInject",
    "RunLoad",
    "RunObserve",
    "RunPausedEvent",
    "RunPayload",
    "RunRequest",
    "RunResumedEvent",
    "RunSnapshot",
    "RunStartedEvent",
    "Scenario",
    "Session",
    "SessionRequest",
    "SimEvent",
    "Snapshot",
    "SnapshotFrame",
    "SocCriticalEvent",
    "SocCriticalPayload",
    "SocInvalidEvent",
    "SocInvalidPayload",
    "SocLowEvent",
    "SocLowPayload",
    "SolverConfig",
    "SolverPayload",
    "Station",
    "StatsFrame",
    "SubscribeRequest",
    "TariffPeriod",
    "Task",
    "TaskAssignedEvent",
    "TaskAssignedPayload",
    "TaskCompletedEvent",
    "TaskCompletedPayload",
    "TaskReleasedEvent",
    "TaskReleasedPayload",
    "TaskStartedEvent",
    "TaskStartedPayload",
    "TaskStateRecord",
    "TaskUnassignedEvent",
    "TaskUnassignedPayload",
    "TravelLeg",
    "UnsubscribeRequest",
    "Vehicle",
    "VehicleArrivedEvent",
    "VehicleArrivedPayload",
    "VehicleDelayedEvent",
    "VehicleDelayedPayload",
    "VehicleDepartedEvent",
    "VehicleDepartedPayload",
    "VehicleIdleEvent",
    "VehicleIdlePayload",
    "VehicleStateRecord",
    "WorkerCapabilities",
    "WorkerReply",
    "WorkerRequest",
    "WorkerShutdown",
    "WsErrorFrame",
    "WsEventEnvelope",
    "WsFrame",
    "WsRequest",
    "parse_config_version",
    "parse_event",
    "parse_worker_reply",
    "parse_worker_request",
    "parse_ws_frame",
    "parse_ws_request",
    "the_capabilities",
    "the_events",
]
