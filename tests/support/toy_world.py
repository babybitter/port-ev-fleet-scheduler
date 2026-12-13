"""A world for the tests of the simulation kernel.

The engine knows no vehicle: it moves a clock, keeps a queue and asks a
policy. To test that apart from the world of vehicles, tasks and chargers, this
is a world of one rule. A task given to a vehicle is started when the vehicle
is free and the task is released, and is done a fixed time later. It has the
switches a test needs to make a world misbehave, and it writes down what it is
told, so that a test can see what the engine did with it.

The policies it is run under are in ``toy_policies.py``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    EdgeDirection,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    LoadClass,
    LoadRegime,
    Minutes,
    Node,
    Percent,
    Scenario,
    Task,
    TravelLeg,
    Vehicle,
    VehicleState,
    ZoneType,
)
from portev.sim import (
    Action,
    Activity,
    Assign,
    Assignment,
    ChargerStatus,
    ChargerView,
    Disturbance,
    EventDraft,
    GiveUp,
    IllegalTransition,
    Line,
    Moment,
    Observation,
    Outcome,
    QualityStatus,
    Refused,
    SimScenario,
    TaskStatus,
    TaskView,
    VehicleView,
)
from portev.sim._json import field_of, mapping, number, sequence, text
from portev.sim.errors import BrokenState

RELEASED = "task.released"
ASSIGNED = "task.assigned"
STARTED = "task.started"
COMPLETED = "task.completed"
UNASSIGNED = "task.unassigned"
INJECTED = "disturbance.injected"
APPLIED = "disturbance.applied"
EXPIRED = "disturbance.expired"

HOW_LONG = Minutes(10.0)
"""How long a task takes in the toy world."""
HALF_FULL = Percent(80.0)
"""The charge of every vehicle of the toy world. It never changes."""
THE_PLAN = "TOY-PLAN-1"
A_SHIFT = Minutes(480.0)
"""The length of the shift of the toy scenario."""
AT_START = Minutes(0.0)
"""The first minute of the shift."""


def small_scenario(shift_length_min: Minutes = A_SHIFT) -> SimScenario:
    """A scenario small enough to hold in the head: three nodes, two vehicles, one charger.

    The tasks are placed where the tests of the clock need them. T0 is released
    at the first minute, T1 and T2 at the same minute, T3 in the middle of the
    shift, T4 too late to be done by it, and T5 after it.
    """
    nodes = [
        Node(f"N{number}", 0, number, Kilometres(0.5 * number), Kilometres(0.0), ZoneType.YARD)
        for number in range(3)
    ]
    edges = [
        Edge(
            f"E{a}{b}",
            f"N{a}",
            f"N{b}",
            Kilometres(0.5),
            Minutes(1.0),
            1.0,
            EdgeDirection.BIDIRECTIONAL,
        )
        for a, b in ((0, 1), (1, 2))
    ]
    legs = []
    for a in range(3):
        for b in range(3):
            far = float(abs(a - b))
            legs.append(
                TravelLeg(
                    f"N{a}",
                    f"N{b}",
                    Kilometres(0.5 * far),
                    Minutes(far),
                    Kilometres(0.5 * far),
                    Minutes(far),
                )
            )
    releases = (0.0, 10.0, 10.0, 200.0, 475.0, 485.0)
    tasks = [
        Task(
            f"T{number}",
            Minutes(releases[number]),
            Minutes(releases[number] + 100.0),
            2,
            "N0",
            "N1",
            LoadClass.STANDARD,
            Kilometres(0.5),
            Minutes(1.0),
            Minutes(1.0),
            KilowattHoursPerKilometre(2.0),
            KilowattHours(1.0),
        )
        for number in range(len(releases))
    ]
    vehicles = [
        Vehicle(
            f"V{number}",
            "N0",
            HALF_FULL,
            KilowattHours(100.0),
            Percent(15.0),
            Percent(35.0),
            Percent(80.0),
            KilowattHoursPerKilometre(2.0),
        )
        for number in range(2)
    ]
    domain = Scenario(
        scenario_id="TOY",
        seed=1,
        load_regime=LoadRegime.NORMAL,
        shift_length_min=shift_length_min,
        generation_version="toy",
        nodes=nodes,
        edges=edges,
        legs=legs,
        tasks=tasks,
        vehicles=vehicles,
        stations=[ChargingStation("TOY-ST01", "N0", Kilowatts(60.0))],
        chargers=[
            Charger("TOY-C01", "TOY-ST01", "N0", Kilowatts(60.0), Minutes(0.0), shift_length_min)
        ],
    )
    return SimScenario(domain, None, (), (), ())


@dataclass
class ToyTask:
    task_id: str
    release_min: Minutes
    status: TaskStatus = TaskStatus.PENDING
    vehicle_id: str | None = None


@dataclass
class ToyVehicle:
    vehicle_id: str
    node_id: str
    free_from_min: Minutes = AT_START


@dataclass
class ToyWorld:
    """A task is done `duration_min` after it is started by a vehicle that is free."""

    scenario: SimScenario
    duration_min: Minutes = HOW_LONG
    now: Minutes = AT_START
    """The minute of the last observation, which is what a plan is worked out from."""
    closed_at: Minutes | None = None
    fails_on: str | None = None
    """An event type at which the world refuses to do what the event says."""
    puts_events_in_the_past: bool = False
    drops_what_it_injects: bool = False
    tasks: dict[str, ToyTask] = field(init=False)
    vehicles: dict[str, ToyVehicle] = field(init=False)
    told: list[str] = field(init=False, default_factory=list)
    """The types of the events the world was told, in order. A test reads it; it is not saved."""

    def __post_init__(self) -> None:
        self.tasks = {
            task_id: ToyTask(task_id, task.release_min)
            for task_id, task in self.scenario.tasks.items()
        }
        self.vehicles = {
            vehicle_id: ToyVehicle(vehicle_id, vehicle.initial_node)
            for vehicle_id, vehicle in self.scenario.vehicles.items()
        }

    # --- the contract with the kernel --------------------------------------------------------

    def start(self, line: Line) -> None:
        for task in self.tasks.values():
            line.later(
                EventDraft(task.release_min, RELEASED, task.task_id, self._about(task.task_id)),
                tag=f"release:{task.task_id}",
            )

    def advance(self, event: EventDraft, line: Line) -> None:
        if event.type == self.fails_on:
            raise IllegalTransition(f"task {event.entity}", "toy-refusal", f"at {event.type}")
        task = self.tasks.get(event.entity)
        if event.type == RELEASED:
            if task is None or task.status is not TaskStatus.PENDING:
                raise IllegalTransition(event.entity, "released-once", "it was released already")
            task.status = TaskStatus.RELEASED
        elif event.type == STARTED:
            if task is None or task.status is not TaskStatus.ASSIGNED:
                raise IllegalTransition(event.entity, "started-when-given", "it was not given")
            task.status = TaskStatus.STARTED
        elif event.type == COMPLETED:
            if task is None or task.status is not TaskStatus.STARTED:
                raise IllegalTransition(event.entity, "done-when-started", "it was not started")
            task.status = TaskStatus.COMPLETED
            if task.vehicle_id is not None:
                self.vehicles[task.vehicle_id].free_from_min = event.t
        self.told.append(event.type)

    def finish(self, at_min: Minutes, line: Line) -> None:
        self.closed_at = at_min

    def observe(self, moment: Moment) -> Observation:
        self.now = moment.now
        scenario = self.scenario
        return Observation(
            moment=moment,
            scenario_id=scenario.scenario_id,
            shift=scenario.shift,
            vehicles={
                vehicle_id: VehicleView(
                    VehicleState(
                        scenario.vehicles[vehicle_id],
                        vehicle.node_id,
                        HALF_FULL,
                        vehicle.free_from_min,
                    ),
                    Activity.IDLE,
                    None,
                    vehicle.node_id,
                    HALF_FULL,
                    QualityStatus.VALID,
                )
                for vehicle_id, vehicle in self.vehicles.items()
            },
            chargers={
                charger_id: ChargerView(
                    charger, ChargerStatus.AVAILABLE, charger.available_from_min, (), ()
                )
                for charger_id, charger in scenario.chargers.items()
            },
            tasks={
                task_id: TaskView(scenario.tasks[task_id], task.status, task.vehicle_id, None, None)
                for task_id, task in self.tasks.items()
            },
            tariff=scenario.tariff,
            disturbances=(),
        )

    def preview(self, action: Action) -> Outcome | None:
        return self._plan(action)

    def commit(self, action: Action, line: Line) -> Outcome | None:
        return self._plan(action, line)

    def inject(self, disturbance: Disturbance, line: Line) -> None:
        about: dict[str, object] = {
            "disturbance_id": disturbance.event_id,
            "event_type": disturbance.event_type,
            "target_id": disturbance.target_id,
            "magnitude": disturbance.magnitude,
            "unit": disturbance.unit,
        }
        line.say(INJECTED, disturbance.event_id, about | {"apply_at_min": disturbance.start_min})
        tag = line.label()
        line.later(EventDraft(disturbance.start_min, APPLIED, disturbance.event_id, about), tag=tag)
        line.later(EventDraft(disturbance.end_min, EXPIRED, disturbance.event_id, about), tag=tag)
        if self.drops_what_it_injects:
            line.drop(tag)

    def to_json(self) -> Mapping[str, object]:
        return {
            "duration_min": self.duration_min,
            "now": self.now,
            "closed_at": self.closed_at,
            "tasks": [
                [task.task_id, task.release_min, task.status.value, task.vehicle_id]
                for task in self.tasks.values()
            ],
            "vehicles": [
                [vehicle.vehicle_id, vehicle.node_id, vehicle.free_from_min]
                for vehicle in self.vehicles.values()
            ],
        }

    def restore(self, data: object) -> None:
        saved = mapping(data, "the toy world")
        self.duration_min = Minutes(
            number(field_of(saved, "duration_min", "the toy world"), "the length of a task")
        )
        self.now = Minutes(number(field_of(saved, "now", "the toy world"), "the minute"))
        closed_at = field_of(saved, "closed_at", "the toy world")
        self.closed_at = None if closed_at is None else Minutes(number(closed_at, "the end"))
        tasks: dict[str, ToyTask] = {}
        for item in sequence(field_of(saved, "tasks", "the toy world"), "the tasks"):
            task_id, release_min, status, vehicle_id = _parts(item, 4, "a task of the toy world")
            which = text(task_id, "the identifier of a task of the toy world")
            tasks[which] = ToyTask(
                which,
                Minutes(number(release_min, "the release of a task")),
                _status(status),
                None if vehicle_id is None else text(vehicle_id, "the vehicle given a task"),
            )
        vehicles: dict[str, ToyVehicle] = {}
        for item in sequence(field_of(saved, "vehicles", "the toy world"), "the vehicles"):
            vehicle_id, node_id, free_from = _parts(item, 3, "a vehicle of the toy world")
            which = text(vehicle_id, "the identifier of a vehicle of the toy world")
            vehicles[which] = ToyVehicle(
                which,
                text(node_id, "where a vehicle of the toy world stands"),
                Minutes(number(free_from, "the minute a vehicle is free from")),
            )
        self.tasks = tasks
        self.vehicles = vehicles

    # --- what a plan is ----------------------------------------------------------------------

    def _plan(self, action: Action, line: Line | None = None) -> Outcome | None:
        """What comes of `action`, worked out from the minute the run is at.

        With `line` it is done as well: said, and kept in the tasks and the vehicles.
        The kernel does not look at the kind of an action; whether a world can
        do it is the world's to say.
        """
        if isinstance(action, GiveUp):
            return self._leave(action, line)
        if not isinstance(action, Assign):
            return Refused(f"the toy world cannot {action.kind}")
        return self._give(action, line)

    def _leave(self, action: GiveUp, line: Line | None) -> Refused | None:
        task = self.tasks.get(action.task_id)
        if task is None or task.status is not TaskStatus.RELEASED:
            return Refused(f"task {action.task_id} is not waiting to be given")
        if line is not None:
            line.say(
                UNASSIGNED,
                task.task_id,
                {"task_id": task.task_id, "vehicle_id": None, "reason": "no_feasible_vehicle"},
            )
            task.status = TaskStatus.UNASSIGNED
        return None

    def _give(self, action: Assign, line: Line | None) -> Assignment | Refused:
        task = self.tasks.get(action.task_id)
        vehicle = self.vehicles.get(action.vehicle_id)
        if task is None or vehicle is None or task.status is not TaskStatus.RELEASED:
            return Refused(f"task {action.task_id} cannot be given to {action.vehicle_id}")
        now = self.now if line is None else line.now
        start = max(now, task.release_min, vehicle.free_from_min)
        finish = Minutes(start + self.duration_min)
        plan = Assignment(
            action.vehicle_id,
            task.task_id,
            None,
            now,
            start,
            finish,
            HALF_FULL,
            Percent(79.0),
            KilowattHours(1.0),
            Kilometres(0.5),
            True,
            Minutes(0.0),
        )
        if line is not None:
            self._put(line, action.vehicle_id, task.task_id, start, finish)
            task.status = TaskStatus.ASSIGNED
            task.vehicle_id = action.vehicle_id
            vehicle.free_from_min = finish
        return plan

    def _put(
        self, line: Line, vehicle_id: str, task_id: str, start: Minutes, finish: Minutes
    ) -> None:
        """Say that the task is given, and put its start and its end on the queue."""
        line.say(
            ASSIGNED,
            task_id,
            {
                "task_id": task_id,
                "vehicle_id": vehicle_id,
                "plan_id": THE_PLAN,
                "plan_version": 1,
                "planned_start_min": start,
                "planned_finish_min": finish,
            },
        )
        tag = line.label()
        who: dict[str, object] = {"task_id": task_id, "vehicle_id": vehicle_id}
        if self.puts_events_in_the_past:
            line.later(EventDraft(Minutes(line.now - 1.0), STARTED, task_id, who), tag=tag)
        line.later(
            EventDraft(start, STARTED, task_id, who | {"start_min": start}),
            tag=tag,
        )
        deadline = self.scenario.tasks[task_id].deadline_min
        line.later(
            EventDraft(
                finish,
                COMPLETED,
                task_id,
                who
                | {
                    "start_min": start,
                    "finish_min": finish,
                    "deadline_min": deadline,
                    "tardiness_min": Minutes(0.0),
                    "on_time": True,
                    "energy_kwh": KilowattHours(1.0),
                },
            ),
            tag=tag,
        )

    def _about(self, task_id: str) -> dict[str, object]:
        task = self.scenario.tasks[task_id]
        return {
            "task_id": task_id,
            "vehicle_id": None,
            "origin_node": task.origin_node,
            "destination_node": task.destination_node,
            "release_min": task.release_min,
            "deadline_min": task.deadline_min,
            "priority": task.priority,
        }


class Quiet(ToyWorld):
    """A world in which nothing is scheduled: the queue is empty once the run has started."""

    def start(self, line: Line) -> None:
        pass


def _parts(item: object, how_many: int, what: str) -> Sequence[object]:
    parts = sequence(item, what)
    if len(parts) != how_many:
        raise BrokenState(f"{what} is {item!r}; it has {how_many} parts")
    return parts


def _status(value: object) -> TaskStatus:
    name = text(value, "the status of a task")
    try:
        return TaskStatus(name)
    except ValueError as error:
        raise BrokenState(f"{name!r} is not a status a task can be in") from error
