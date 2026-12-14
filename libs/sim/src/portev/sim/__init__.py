"""The simulation kernel: a clock, the events still to come, and the decision points.

The kernel runs a shift as a sequence of events. At the events that call for
a decision it stops, shows the policy the run as it stands, and does what the
policy asks; what an action does to the vehicles, the tasks and the chargers
is the world's (``FleetWorld`` is the one of a terminal yard). It is pure
Python: it reads and writes nothing, takes nothing from the machine (not even
the time of day), and depends on nothing outside the standard library and the
domain kernel. ``libs/sim/tests/test_purity.py`` holds it to that.

To use it, load a scenario with :func:`load_scenario`, give it a world and a
policy, and step::

    scenario = load_scenario(scenario_contract.model_dump())
    engine = SimEngine.load(scenario, FleetWorld(scenario), policy, run_id="RUN-1", seed=20261212)
    while not (step := engine.step_to()).finished:
        keep(step.events, step.decisions, engine.export_state())
"""

from portev.sim.actions import Action, Assign, Assignment, ChargePlan, GiveUp, Outcome, Refused
from portev.sim.decisions import (
    Candidate,
    DecisionContext,
    DecisionPoint,
    DecisionRecord,
    Dispatcher,
)
from portev.sim.engine import (
    CANCELLED,
    COMPLETED,
    DEFAULT_TRIGGERS,
    FAILED,
    INITIAL,
    STATE_FORMAT,
    Line,
    SimEngine,
    StepResult,
    Stop,
    World,
)
from portev.sim.errors import (
    BrokenState,
    DecisionLoopRanAway,
    IllegalTransition,
    RunIsOver,
    SimError,
    TimeGoesBack,
)
from portev.sim.events import TIME_DIGITS, Event, EventDraft, EventQueue, on_the_clock
from portev.sim.fleet import (
    ACTIVITY_RULE,
    STATUS_RULE,
    Booking,
    BookingStatus,
    Charge,
    ChargeLevel,
    ChargerRecord,
    Queueing,
    Standing,
    TaskRecord,
    VehicleRecord,
    Way,
    Worked,
    fallen_to,
    level_of,
)
from portev.sim.loading import load_scenario
from portev.sim.observation import (
    Activity,
    ChargerStatus,
    ChargerView,
    Moment,
    Observation,
    ObservationInput,
    ObservationOutcome,
    QualityStatus,
    Reservation,
    TaskStatus,
    TaskView,
    VehicleView,
)
from portev.sim.plans import slot, work_out
from portev.sim.scenario import (
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FaultType,
    QualityCase,
    Severity,
    SimScenario,
    TariffPeriod,
    TariffType,
)
from portev.sim.seeds import LARGEST_SEED, Seeds, derived
from portev.sim.world import FleetWorld

__all__ = [
    "ACTIVITY_RULE",
    "CANCELLED",
    "COMPLETED",
    "DEFAULT_TRIGGERS",
    "FAILED",
    "INITIAL",
    "LARGEST_SEED",
    "STATE_FORMAT",
    "STATUS_RULE",
    "TIME_DIGITS",
    "Action",
    "Activity",
    "Assign",
    "Assignment",
    "Booking",
    "BookingStatus",
    "BrokenState",
    "Candidate",
    "Charge",
    "ChargeLevel",
    "ChargePlan",
    "ChargerRecord",
    "ChargerStatus",
    "ChargerView",
    "DecisionContext",
    "DecisionLoopRanAway",
    "DecisionPoint",
    "DecisionRecord",
    "Dispatcher",
    "Disturbance",
    "DisturbanceType",
    "DisturbanceUnit",
    "Event",
    "EventDraft",
    "EventQueue",
    "FaultType",
    "FleetWorld",
    "GiveUp",
    "IllegalTransition",
    "Line",
    "Moment",
    "Observation",
    "ObservationInput",
    "ObservationOutcome",
    "Outcome",
    "QualityCase",
    "QualityStatus",
    "Queueing",
    "Refused",
    "Reservation",
    "RunIsOver",
    "Seeds",
    "Severity",
    "SimEngine",
    "SimError",
    "SimScenario",
    "Standing",
    "StepResult",
    "Stop",
    "TariffPeriod",
    "TariffType",
    "TaskRecord",
    "TaskStatus",
    "TaskView",
    "TimeGoesBack",
    "VehicleRecord",
    "VehicleView",
    "Way",
    "Worked",
    "World",
    "derived",
    "fallen_to",
    "level_of",
    "load_scenario",
    "on_the_clock",
    "slot",
    "work_out",
]
