"""The entities of a run as it stands: the vehicles, the tasks and the chargers.

A vehicle is in one activity at a time, a task in one status and a charger in
one status. From which an event may take each to which is written down here
once. Every event is looked up here before anything is altered, and one that
does not fit leaves the entity as it was.

The battery of a vehicle is followed in kilowatt hours. A percentage is how it
is told, never how it is kept: the two are each other's rounding, and at the
reserve that rounding is the whole difference.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from portev.domain import Charger, Minutes, Task, Vehicle, VehicleState, Window
from portev.domain.units import Kilometres, KilowattHours, Percent
from portev.sim.actions import Assignment, ChargePlan
from portev.sim.errors import IllegalTransition
from portev.sim.events import on_the_clock
from portev.sim.observation import Activity, ChargerStatus, QualityStatus, TaskStatus

# --- how things are named, in the event catalog and on the tables of the database -----------

RELEASED = "task.released"
ASSIGNED = "task.assigned"
STARTED = "task.started"
COMPLETED = "task.completed"
UNASSIGNED = "task.unassigned"
DEPARTED = "vehicle.departed"
ARRIVED = "vehicle.arrived"
IDLE = "vehicle.idle"
DELAYED = "vehicle.delayed"
QUEUED = "charge.queued"
CHARGE_STARTED = "charge.started"
CHARGE_ENDED = "charge.ended"
CHARGE_CANCELLED = "charge.cancelled"
OUTAGE = "charger.outage"
RESTORED = "charger.restored"
CHARGER_STALE = "charger.stale"
LOW = "soc.low"
CRITICAL = "soc.critical"
SOC_INVALID = "soc.invalid"
INJECTED = "disturbance.injected"
APPLIED = "disturbance.applied"
EXPIRED = "disturbance.expired"
QUALITY_QUARANTINED = "quality.quarantined"
QUALITY_DEDUPLICATED = "quality.deduplicated"
QUALITY_STALE = "quality.stale"

# Why a vehicle leaves a node.
EMPTY = "empty"
TO_CHARGER = "to_charger"
LOADED = "loaded"

# Why a charge ended before its target, or was dropped before it began.
TARGET_REACHED = "target_reached"
NEED_COVERED = "need_covered"
CHARGER_OUTAGE = "charger_outage"
SHIFT_END = "shift_end"
PLAN_SUPERSEDED = "plan_superseded"

# Why a task is left without a vehicle.
NO_FEASIBLE_VEHICLE = "no_feasible_vehicle"
UNASSIGNED_BECAUSE = (
    NO_FEASIBLE_VEHICLE,
    "preempted",
    "vehicle_unavailable",
    "deadline_passed",
    "cancelled",
)

ACTIVITY_RULE = "activity_transition"
STATUS_RULE = "status_transition"


class Queueing(StrEnum):
    """How a charger is promised to the vehicles asked for it."""

    TAIL = "tail"
    """After the last stretch kept on it, whether or not something is free before that.

    A queue takes vehicles in the order they came.
    """
    EARLIEST = "earliest"
    """At the first stretch from the vehicle's arrival on that nothing keeps."""


class BookingStatus(StrEnum):
    """What became of a charger kept for a vehicle.

    The names are those of the reservation table.
    """

    ACTIVE = "active"
    """Still kept, and the charge not over."""
    COMPLETED = "completed"
    """The vehicle was plugged in for it, whatever the charge came to."""
    CANCELLED = "cancelled"
    """Dropped before the vehicle was plugged in."""


class ChargeLevel(StrEnum):
    """What was last said of the battery of a vehicle."""

    OK = "ok"
    LOW = "low"
    CRITICAL = "critical"


CRITICAL_WITHIN_PCT = Percent(5.0)
"""How close to its reserve a battery has to be for its vehicle to be said
critical: less than this many points above it."""

FALLING = (ChargeLevel.OK, ChargeLevel.LOW, ChargeLevel.CRITICAL)
"""The levels, from the best said to the worst."""


def level_of(soc_pct: Percent, vehicle: Vehicle) -> ChargeLevel:
    """What is to be said of the battery of `vehicle` at `soc_pct`."""
    if soc_pct < vehicle.reserve_soc_pct + CRITICAL_WITHIN_PCT:
        return ChargeLevel.CRITICAL
    if soc_pct <= vehicle.charge_threshold_pct:
        return ChargeLevel.LOW
    return ChargeLevel.OK


def fallen_to(said: ChargeLevel, now: ChargeLevel) -> str | None:
    """The event to say of a battery that was last said `said` and now stands at `now`.

    Nothing unless it fell to a worse level: a battery that is low is said so
    once, and not again at every stop until it is charged.
    """
    if FALLING.index(now) <= FALLING.index(said):
        return None
    return CRITICAL if now is ChargeLevel.CRITICAL else LOW


# --- from which state an event may take an entity, and to which -----------------------------


@dataclass(frozen=True, slots=True)
class Step[State]:
    """What one kind of event does to the state of an entity.

    `into` is none for an event that leaves the entity in the state it is in:
    such an event only tells.
    """

    out_of: frozenset[State]
    into: State | None

    @classmethod
    def told_when(cls, *states: State) -> Step[State]:
        """An event that changes nothing, so long as it finds the entity in one of `states`."""
        return cls(frozenset(states), None)


@dataclass(frozen=True, slots=True)
class Transitions[State]:
    """From which state each event may take an entity of one kind, and to which.

    An event is given by what it has the entity do, in a few words for when it
    cannot, and by its steps: the first that fits the state is the one taken.
    """

    kind: str
    rule: str
    steps: Mapping[str, tuple[str, tuple[Step[State], ...]]]

    def left_in(self, state: State, event: str, who: str, *only: Step[State]) -> State:
        """The state `event` leaves an entity in when it is in `state`.

        Of the steps of the event, or of `only` when the event says which ones
        can apply. ``IllegalTransition`` when none fits, and the entity is left
        as it was.
        """
        said, steps = self.steps[event]
        fitting = only or steps
        for step in fitting:
            if state in step.out_of:
                return state if step.into is None else step.into
        allowed = sorted({each for step in fitting for each in step.out_of}, key=str)
        raise IllegalTransition(
            who,
            self.rule,
            f"it is {state} when {event} happens, and only a {self.kind}"
            f" that is {_said(allowed)} can then {said}",
        )


def _said(states: Iterable[object]) -> str:
    listed = [str(state) for state in states]
    if len(listed) == 1:
        return listed[0]
    return ", ".join(listed[:-1]) + " or " + listed[-1]


# --- a vehicle --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Standing:
    """A vehicle at a node with an amount in the battery, from a minute of the shift."""

    node_id: str
    soc_kwh: float
    """What is in the battery. Kept in kilowatt hours; told in percentages only."""
    from_min: Minutes


@dataclass(frozen=True, slots=True)
class Way:
    """A vehicle going from one node to another, and what the way takes out of its battery."""

    from_node: str
    to_node: str
    depart_min: Minutes
    arrive_min: Minutes
    distance_km: Kilometres
    travel_min: Minutes
    energy_kwh: KilowattHours
    leaves_with_kwh: float
    arrives_with_kwh: float

    @property
    def is_nowhere(self) -> bool:
        """True when the vehicle is at the node already: there is no way to go, and none is told."""
        return self.distance_km == 0.0 and self.travel_min == 0.0


@dataclass(frozen=True, slots=True)
class Charge:
    """The charge an assignment begins with.

    The way to the charger, what the charge comes to, and why it ends there.
    """

    plan: ChargePlan
    to_charger: Way
    charged_kwh: float
    """What is in the battery when the charge is over: the level charged to, exactly."""
    ends_with: str
    """Why the charge ends where it does: it reached its target, or covered the need of the task."""
    place: int
    """Its place in the queue of the charger on arriving there: 1 when it is first."""
    way: str
    """The label of the events of the way to the charger.

    An outage lets the vehicle finish that way, so it is labelled apart.
    """


@dataclass(frozen=True, slots=True)
class Worked:
    """An assignment as it was worked out when the task was given, kept to as its events happen.

    The events tell the battery in percentages. What is in it at each stop is
    kept here, and read by the world and never from a percentage.
    """

    assignment: Assignment
    stood_kwh: float
    """What was in the battery where the vehicle stood when it was given the task."""
    charge: Charge | None
    """None when the vehicle sets out for the task as it is."""
    to_origin: Way
    loaded: Way
    tag: str
    """The label under which the events of the assignment are put on the queue."""
    free: Standing
    """Where the vehicle will be when the task is done."""


SETS_OUT = Step(frozenset({Activity.IDLE}), Activity.MOVING_EMPTY)
CARRIES = Step(frozenset({Activity.HANDLING}), Activity.MOVING_LOADED)
ARRIVES = Step(frozenset({Activity.MOVING_EMPTY, Activity.MOVING_LOADED}), Activity.IDLE)
TAKES_UP = Step(frozenset({Activity.IDLE}), Activity.HANDLING)
IS_IDLE = Step[Activity].told_when(Activity.IDLE)
RETURNS = Step(frozenset({Activity.UNAVAILABLE, Activity.QUARANTINED}), Activity.IDLE)
JOINS_THE_QUEUE = Step(frozenset({Activity.IDLE}), Activity.QUEUED)
IS_PLUGGED_IN = Step(frozenset({Activity.QUEUED}), Activity.CHARGING)
IS_UNPLUGGED = Step(frozenset({Activity.CHARGING}), Activity.IDLE)
LEAVES_THE_QUEUE = Step(frozenset({Activity.QUEUED}), Activity.IDLE)
GOES_ON = Step[Activity].told_when(Activity.MOVING_EMPTY)
GOES_UNAVAILABLE = Step(frozenset({Activity.IDLE, Activity.UNAVAILABLE}), Activity.UNAVAILABLE)
STAYS_DELAYED = Step[Activity].told_when(
    Activity.MOVING_EMPTY,
    Activity.HANDLING,
    Activity.MOVING_LOADED,
    Activity.QUEUED,
    Activity.CHARGING,
    Activity.QUARANTINED,
)
QUARANTINES = Step(frozenset({Activity.IDLE, Activity.QUARANTINED}), Activity.QUARANTINED)
STAYS_QUARANTINED = Step[Activity].told_when(
    Activity.MOVING_EMPTY,
    Activity.HANDLING,
    Activity.MOVING_LOADED,
    Activity.QUEUED,
    Activity.CHARGING,
    Activity.UNAVAILABLE,
)

VEHICLE = Transitions[Activity](
    "vehicle",
    ACTIVITY_RULE,
    {
        DEPARTED: ("set out", (SETS_OUT, CARRIES)),
        ARRIVED: ("arrive", (ARRIVES,)),
        # The task's events that are the vehicle's doing too.
        STARTED: ("take up a task", (TAKES_UP,)),
        IDLE: ("be idle", (IS_IDLE, RETURNS)),
        DELAYED: ("be delayed", (GOES_UNAVAILABLE, STAYS_DELAYED)),
        SOC_INVALID: ("have invalid SOC", (QUARANTINES, STAYS_QUARANTINED)),
        QUEUED: ("join the queue of a charger", (JOINS_THE_QUEUE,)),
        CHARGE_STARTED: ("be plugged in", (IS_PLUGGED_IN,)),
        CHARGE_ENDED: ("be unplugged", (IS_UNPLUGGED,)),
        # Before it was plugged in: it waits no longer, or goes on to the node it set out for.
        CHARGE_CANCELLED: ("lose the charger it was promised", (LEAVES_THE_QUEUE, GOES_ON)),
    },
)


@dataclass
class VehicleRecord:
    """A vehicle of the run: what it is doing, where, with what, and what it has been given."""

    vehicle: Vehicle
    activity: Activity
    stands: Standing
    """Where it is at the minute, with what in the battery, since when."""
    when_free: Standing
    """Where it will be when it is free, with what, free from when.

    What it has been given is in this.
    """
    charger_id: str | None = None
    """The charger it is on its way to, waits at or is plugged into."""
    quality: QualityStatus = QualityStatus.VALID
    level: ChargeLevel = ChargeLevel.OK
    """What was last said of its battery."""
    work: list[Worked] = field(default_factory=list[Worked])
    """What it has been given and not finished, in the order it was given.

    The first is the one whose events are happening.
    """
    on_the_way: Way | None = None
    """The way it is on to a charger that was taken from it.

    A vehicle that has set out is left to arrive. Of all it was to do there,
    this way is the only thing kept.
    """
    delayed_until_min: Minutes | None = None
    """Minute until which an injected vehicle delay keeps the vehicle unavailable once free."""
    pending_quarantine: bool = False
    """True when an invalid SOC arrived mid-commitment and quarantines the vehicle once idle."""

    @classmethod
    def at_start(cls, vehicle: Vehicle) -> VehicleRecord:
        """The vehicle as the run starts: where the scenario puts it, with what it starts with."""
        standing = Standing(
            vehicle.initial_node,
            vehicle.soc_kwh_at(vehicle.initial_soc_pct),
            Minutes(0.0),
        )
        return cls(
            vehicle,
            Activity.IDLE,
            standing,
            standing,
            level=level_of(vehicle.initial_soc_pct, vehicle),
        )

    @property
    def vehicle_id(self) -> str:
        return self.vehicle.vehicle_id

    @property
    def name(self) -> str:
        return self.vehicle.name

    @property
    def task_id(self) -> str | None:
        """The task it has been given and not finished; none when it has none."""
        return None if not self.work else self.work[0].assignment.task_id

    @property
    def soc_pct(self) -> Percent:
        """The charge of the battery where it stands, as it is told."""
        return self.soc_pct_at(self.stands.soc_kwh)

    def soc_pct_at(self, soc_kwh: float) -> Percent:
        return self.vehicle.soc_pct_at(KilowattHours(soc_kwh))

    def state_when_free(self) -> VehicleState:
        """The vehicle as it will be when it is free: what a task given to it starts from."""
        free = self.when_free
        return VehicleState(
            self.vehicle, free.node_id, self.soc_pct_at(free.soc_kwh), free.from_min
        )

    def following(self, event: str, *only: Step[Activity]) -> Activity:
        """The activity `event` leaves it in, looked up before anything is altered."""
        return VEHICLE.left_in(self.activity, event, self.name, *only)


# --- a task ----------------------------------------------------------------------------------

KNOWN = Step(frozenset({TaskStatus.PENDING}), TaskStatus.RELEASED)
TAKEN_BACK = Step(frozenset({TaskStatus.ASSIGNED}), TaskStatus.RELEASED)
GIVEN = Step(frozenset({TaskStatus.PENDING, TaskStatus.RELEASED}), TaskStatus.ASSIGNED)
BEGUN = Step(frozenset({TaskStatus.ASSIGNED}), TaskStatus.STARTED)
DONE = Step(frozenset({TaskStatus.STARTED}), TaskStatus.COMPLETED)
DONE_AFTER_SHIFT = Step(frozenset({TaskStatus.STARTED}), TaskStatus.COMPLETED_AFTER_SHIFT)
LEFT_ALONE = Step(frozenset({TaskStatus.PENDING, TaskStatus.RELEASED}), TaskStatus.UNASSIGNED)
# Released while a vehicle is already on its way for it, or after it was left alone.
RELEASED_ANYWAY = Step[TaskStatus].told_when(TaskStatus.ASSIGNED, TaskStatus.UNASSIGNED)

WAITING = frozenset({TaskStatus.PENDING, TaskStatus.RELEASED})
"""A task that can be given: known, and given to no vehicle."""
BEGUN_OR_DONE = frozenset(
    {TaskStatus.STARTED, TaskStatus.COMPLETED, TaskStatus.COMPLETED_AFTER_SHIFT}
)
"""A task that has begun, on paper or in the shift."""
DONE_WITH = frozenset({TaskStatus.COMPLETED, TaskStatus.COMPLETED_AFTER_SHIFT})
"""A task that is over, in the shift or on paper."""

TASK = Transitions[TaskStatus](
    "task",
    STATUS_RULE,
    {
        # Told of its release, a task that was given before it is released is left as it is.
        # TAKEN_BACK is not among these: a task is taken back only when the world
        # gives it back itself, and names that step.
        RELEASED: ("be released", (KNOWN, RELEASED_ANYWAY)),
        ASSIGNED: ("be given", (GIVEN,)),
        STARTED: ("begin", (BEGUN,)),
        COMPLETED: ("be done", (DONE,)),
        UNASSIGNED: ("be left without a vehicle", (LEFT_ALONE,)),
    },
)


@dataclass
class TaskRecord:
    """A task of the run and where it stands."""

    task: Task
    status: TaskStatus = TaskStatus.PENDING
    vehicle_id: str | None = None
    planned_start_min: Minutes | None = None
    planned_finish_min: Minutes | None = None

    @property
    def task_id(self) -> str:
        return self.task.task_id

    @property
    def name(self) -> str:
        return self.task.name

    def following(self, event: str, *only: Step[TaskStatus]) -> TaskStatus:
        """The status `event` leaves it in, looked up before anything is altered."""
        return TASK.left_in(self.status, event, self.name, *only)

    # What came of a task is what was planned for it: a vehicle is held to the
    # plan it was given, so the actual times are the planned ones, from the
    # moment the task began.

    @property
    def actual_start_min(self) -> Minutes | None:
        """When the task began; none until it has."""
        return self.planned_start_min if self.status in BEGUN_OR_DONE else None

    @property
    def actual_finish_min(self) -> Minutes | None:
        """When the task was finished; none until it has been."""
        return self.planned_finish_min if self.status in DONE_WITH else None

    @property
    def tardiness_min(self) -> Minutes | None:
        """How late the task is; none until it is finished."""
        finished = self.actual_finish_min
        return None if finished is None else self.task.tardiness_at(finished)

    @property
    def on_time(self) -> bool | None:
        """Whether the task was on time; none until it is finished."""
        finished = self.actual_finish_min
        return None if finished is None else self.task.is_on_time_at(finished)


# --- a charger -------------------------------------------------------------------------------


@dataclass
class Booking:
    """A charger kept for a vehicle over a stretch of the shift."""

    booking_id: str
    vehicle_id: str
    task_id: str
    window: Window
    """The minutes the charger is kept: the charge itself."""
    energy_kwh: KilowattHours
    plan_version: int
    status: BookingStatus = BookingStatus.ACTIVE


TAKEN = Step(frozenset({ChargerStatus.AVAILABLE}), ChargerStatus.OCCUPIED)
FREED = Step(frozenset({ChargerStatus.OCCUPIED}), ChargerStatus.AVAILABLE)
FREED_TO_STALE = Step(frozenset({ChargerStatus.OCCUPIED}), ChargerStatus.STALE)
GOES_OUT = Step(
    frozenset({ChargerStatus.AVAILABLE, ChargerStatus.OCCUPIED, ChargerStatus.STALE}),
    ChargerStatus.OUT_OF_SERVICE,
)
KEEPS_OUT = Step[ChargerStatus].told_when(ChargerStatus.OUT_OF_SERVICE)
BACK = Step(frozenset({ChargerStatus.OUT_OF_SERVICE}), ChargerStatus.AVAILABLE)
RECOVER_STALE = Step(frozenset({ChargerStatus.STALE}), ChargerStatus.AVAILABLE)
STALENS = Step(frozenset({ChargerStatus.AVAILABLE, ChargerStatus.STALE}), ChargerStatus.STALE)
KEEPS_STALE_ACTIVE = Step[ChargerStatus].told_when(
    ChargerStatus.OCCUPIED, ChargerStatus.OUT_OF_SERVICE
)

CHARGER = Transitions[ChargerStatus](
    "charger",
    STATUS_RULE,
    {
        CHARGE_STARTED: ("be plugged into", (TAKEN,)),
        # Also when it went out of service from under the session.
        CHARGE_ENDED: ("be unplugged from", (FREED, KEEPS_OUT)),
        OUTAGE: ("go out of service", (GOES_OUT, KEEPS_OUT)),
        RESTORED: ("come back into service", (BACK, RECOVER_STALE)),
        CHARGER_STALE: ("have stale status", (STALENS, KEEPS_STALE_ACTIVE)),
    },
)


@dataclass
class ChargerRecord:
    """A charger of the run: what is kept on it, and when it is out of service."""

    charger: Charger
    status: ChargerStatus = ChargerStatus.AVAILABLE
    bookings: list[Booking] = field(default_factory=list[Booking])
    """In the order vehicles were promised to it."""
    outages: dict[str, Window] = field(default_factory=dict[str, Window])
    """The stretches it is out of service, by the disturbance that takes it out.

    An outage is among them from the moment it is let into the run, before it
    takes effect, so that nothing is planned in its stretch.
    """
    stale_pending: bool = False
    """True when stale telemetry arrived while occupied/out_of_service."""

    @property
    def is_stale(self) -> bool:
        """Whether stale telemetry currently blocks new reservations on this charger."""
        return self.status is ChargerStatus.STALE or self.stale_pending

    @property
    def charger_id(self) -> str:
        return self.charger.charger_id

    @property
    def name(self) -> str:
        return self.charger.name

    @property
    def node_id(self) -> str:
        return self.charger.node_id

    def active(self) -> list[Booking]:
        """What is still kept on it."""
        return [booking for booking in self.bookings if booking.status is BookingStatus.ACTIVE]

    def busy_until_min(self) -> Minutes:
        """The end of the last stretch kept on it: at the tail, nothing is promised before this."""
        return max(
            (booking.window.end_min for booking in self.active()),
            default=self.charger.available_from_min,
        )

    def is_out(self, at_min: Minutes) -> bool:
        """Told on the clock, as minutes are told apart.

        An outage is over at the minute it is said to end.
        """
        clock = on_the_clock
        return any(
            clock(window.start_min) <= clock(at_min) < clock(window.end_min)
            for window in self.outages.values()
        )

    def following(self, event: str, *only: Step[ChargerStatus]) -> ChargerStatus:
        """The status `event` leaves it in, looked up before anything is altered."""
        return CHARGER.left_in(self.status, event, self.name, *only)
