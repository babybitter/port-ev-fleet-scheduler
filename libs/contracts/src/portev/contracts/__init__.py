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

from typing import Annotated

from pydantic import Field, TypeAdapter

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
from portev.contracts.generated.kpi_summary_v1 import KpiSummary, ReplanLatency
from portev.contracts.generated.kpi_task_result_v1 import KpiTaskResult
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

_EVENTS: TypeAdapter[SimEvent] = TypeAdapter(SimEvent)
_CONFIG_VERSIONS: TypeAdapter[ConfigVersion] = TypeAdapter(ConfigVersion)


def parse_event(data: object) -> SimEvent:
    """Validate one event coming from the simulation worker, the database or a client."""
    return _EVENTS.validate_python(data)


def parse_config_version(data: object) -> ConfigVersion:
    """Validate one configuration profile as stored or as submitted."""
    return _CONFIG_VERSIONS.validate_python(data)


__all__ = [
    "EVENT_CATALOG_VERSION",
    "EVENT_CATEGORIES",
    "EVENT_INFO",
    "EVENT_TYPES",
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
    "Disturbance",
    "DisturbanceAppliedEvent",
    "DisturbanceExpiredEvent",
    "DisturbanceInjectedEvent",
    "DisturbancePayload",
    "Edge",
    "ErrorBody",
    "ErrorDetail",
    "ErrorResponse",
    "EventTypeInfo",
    "KpiSummary",
    "KpiTaskResult",
    "Node",
    "ObjectiveWeightsConfig",
    "ObjectiveWeightsPayload",
    "PlanApprovedEvent",
    "PlanDecidedPayload",
    "PlanProposedEvent",
    "PlanProposedPayload",
    "PlanRejectedEvent",
    "PlanSupersededEvent",
    "QualityDeduplicatedEvent",
    "QualityPayload",
    "QualityQuarantinedEvent",
    "QualityStaleEvent",
    "ReplanLatency",
    "RunFinishedEvent",
    "RunPausedEvent",
    "RunPayload",
    "RunResumedEvent",
    "RunStartedEvent",
    "Scenario",
    "Session",
    "SessionRequest",
    "SimEvent",
    "SocCriticalEvent",
    "SocCriticalPayload",
    "SocInvalidEvent",
    "SocInvalidPayload",
    "SocLowEvent",
    "SocLowPayload",
    "SolverConfig",
    "SolverPayload",
    "Station",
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
    "TaskUnassignedEvent",
    "TaskUnassignedPayload",
    "TravelLeg",
    "Vehicle",
    "VehicleArrivedEvent",
    "VehicleArrivedPayload",
    "VehicleDelayedEvent",
    "VehicleDelayedPayload",
    "VehicleDepartedEvent",
    "VehicleDepartedPayload",
    "VehicleIdleEvent",
    "VehicleIdlePayload",
    "parse_config_version",
    "parse_event",
]
