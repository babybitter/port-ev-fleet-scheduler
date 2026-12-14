"""The world of a run: the vehicles, the tasks and the chargers of a scenario.

It is what the engine leaves to the scenario (``World``, in ``engine``): what
an action and an event do to the entities. A policy asks, and the world answers
what would come of it; what cannot be done is an answer and not an error, and
changes nothing.

What can be done is planned whole the moment it is committed. Every event it
will give rise to goes on the queue at once, with all it will say, and from
then on the vehicle is spoken for until the task is done and the charger until
the charge is over. A vehicle is given tasks one after another, each starting
from where the one before will have left it, and a charger is promised in the
order vehicles are asked for it. So when one thing a vehicle was to do is
taken away, all it was to do after it is taken back with it.

At an event the world looks up what the event does to the entity before
anything is altered (``fleet``), and says at once whatever follows at that
minute. It never takes a vehicle below its reserve: an assignment is refused
whose way or whose task would end below it, and the battery is kept in
kilowatt hours, so that the reserve is never rounded across.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from enum import Enum
from typing import Any

from portev.domain import Minutes, Window, charged_kwh
from portev.sim._json import (
    field_of,
    mapping,
    number,
    one_of,
    read,
    sequence,
    taken,
    text,
    to_json,
    whole,
)
from portev.sim.actions import Action, Assign, GiveUp, Outcome, Refused
from portev.sim.engine import RUN_STARTED, Line
from portev.sim.errors import BrokenState, IllegalTransition, SimError
from portev.sim.events import EventDraft, on_the_clock
from portev.sim.fleet import (
    ACTIVITY_RULE,
    APPLIED,
    ARRIVED,
    ASSIGNED,
    CARRIES,
    CHARGE_CANCELLED,
    CHARGE_ENDED,
    CHARGE_STARTED,
    CHARGER_OUTAGE,
    COMPLETED,
    CRITICAL,
    DEPARTED,
    DONE,
    DONE_AFTER_SHIFT,
    EMPTY,
    EXPIRED,
    IDLE,
    INJECTED,
    LOADED,
    OUTAGE,
    PLAN_SUPERSEDED,
    QUEUED,
    RELEASED,
    RESTORED,
    SETS_OUT,
    SHIFT_END,
    STARTED,
    STATUS_RULE,
    TAKEN_BACK,
    TO_CHARGER,
    UNASSIGNED,
    UNASSIGNED_BECAUSE,
    WAITING,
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
from portev.sim.observation import (
    Activity,
    ChargerStatus,
    ChargerView,
    Moment,
    Observation,
    QualityStatus,
    Reservation,
    TaskStatus,
    TaskView,
    VehicleView,
)
from portev.sim.plans import work_out
from portev.sim.roads import Roads
from portev.sim.scenario import Disturbance, DisturbanceType, SimScenario

FREEING = -1
TAKING = 1
"""Where the events of a charge come among those of their minute. A charger is
freed before anything else happens at that minute and taken after everything
else has, so that a session that ends and one that begins at the same minute,
or an outage that begins there, are told in an order that leaves the charger in
a state each can be told of."""

RESERVATION_RULE = "reservation"


class FleetWorld:
    """The vehicles, the tasks and the chargers of a scenario as a run goes.

    `queueing` is how a charger is promised. At the tail, the default, as the
    fixed baseline does.
    """

    def __init__(self, scenario: SimScenario, *, queueing: Queueing = Queueing.TAIL) -> None:
        self.scenario = scenario
        self.queueing = queueing
        self.now: Minutes = Minutes(0.0)
        self.decision = 0
        """The decision point the policy was last shown. What is given is filed under its number."""
        self.bookings = 0
        """How many bookings have been made; a booking is numbered by it."""
        self.vehicles: dict[str, VehicleRecord] = {
            vehicle_id: VehicleRecord.at_start(vehicle)
            for vehicle_id, vehicle in scenario.vehicles.items()
        }
        self.tasks: dict[str, TaskRecord] = {
            task_id: TaskRecord(task) for task_id, task in scenario.tasks.items()
        }
        self.chargers: dict[str, ChargerRecord] = {
            charger_id: ChargerRecord(charger) for charger_id, charger in scenario.chargers.items()
        }
        self.let_in: dict[str, Disturbance] = {}
        """The disturbances let into the run and not over, by their identifier."""
        self._roads = Roads(scenario.edges.values())

    # --- the contract with the kernel --------------------------------------------------------

    def start(self, line: Line) -> None:
        for vehicle in self.vehicles.values():
            line.later(EventDraft(Minutes(0.0), IDLE, vehicle.vehicle_id, self._idle_of(vehicle)))
        for task in self.tasks.values():
            line.later(
                EventDraft(task.task.release_min, RELEASED, task.task_id, self._about(task, None)),
                tag=_release_of(task.task_id),
            )

    def advance(self, event: EventDraft, line: Line) -> None:
        self.now = event.t
        told = _TOLD.get(event.type)
        if told is None:
            raise SimError(
                f"The world is told of {event.type}, which it puts on the queue of no run"
            )
        told(self, event, line)

    def finish(self, at_min: Minutes, line: Line) -> None:
        """The shift is over.

        A charge under way ends with it, and a task under way is done, on
        paper, at the minute it was going to be: nothing of it is left kept
        for its vehicle to do. A run ended before the shift is over is left as
        it stands.
        """
        self.now = at_min
        if at_min != self.scenario.shift_length_min:
            return
        for vehicle in self.vehicles.values():
            if vehicle.activity is Activity.CHARGING:
                worked = self._given(vehicle, "the end of the shift")
                charge = _charging(worked)
                self._cut(vehicle, charge, worked.assignment.task_id, SHIFT_END, line)
        for task in self.tasks.values():
            if task.status is TaskStatus.STARTED:
                holder = self._given_to(task)
                worked = self._given(holder, "the end of the shift")
                line.say(COMPLETED, task.task_id, self._done_of(task, worked))
                task.status = task.following(COMPLETED, DONE_AFTER_SHIFT)
                holder.work.pop(0)
                holder.charger_id = _heading_for(holder)

    def observe(self, moment: Moment) -> Observation:
        self.now = moment.now
        self.decision = moment.decision
        return Observation(
            moment=moment,
            scenario_id=self.scenario.scenario_id,
            shift=self.scenario.shift,
            vehicles={
                vehicle_id: self._view_of(vehicle) for vehicle_id, vehicle in self.vehicles.items()
            },
            chargers={
                charger.charger_id: self._view_of_charger(charger)
                for charger in self.chargers.values()
            },
            tasks={
                task.task_id: TaskView(
                    task.task,
                    task.status,
                    task.vehicle_id,
                    task.planned_start_min,
                    task.planned_finish_min,
                )
                for task in self.tasks.values()
            },
            tariff=self.scenario.tariff,
            disturbances=tuple(one for one in self.let_in.values() if _during(one, self.now)),
        )

    def move_of(self, vehicle: VehicleRecord) -> tuple[Way, list[str]] | None:
        """The way `vehicle` is on at the minute, and the nodes it passes; none when it stands.

        Told by what it is doing, the way it is on is found as it is when the
        vehicle arrives (``_arriving``): on the road with its task, or going
        empty to the charger of its charge, and otherwise to the origin of its
        task.
        """
        if vehicle.on_the_way is not None:
            way = vehicle.on_the_way
        elif vehicle.activity is Activity.MOVING_LOADED:
            way = vehicle.work[0].loaded
        elif vehicle.activity is Activity.MOVING_EMPTY:
            worked = vehicle.work[0]
            charge = worked.charge
            if charge is None or self.now >= charge.to_charger.arrive_min:
                way = worked.to_origin
            else:
                way = charge.to_charger
        else:
            return None
        return way, self._roads.way(way.from_node, way.to_node)

    def preview(self, action: Action) -> Outcome | None:
        return self._work(action)

    def commit(self, action: Action, line: Line) -> Outcome | None:
        self.now = line.now
        return self._work(action, line)

    def inject(self, disturbance: Disturbance, line: Line) -> None:
        """Let a charger outage into the run.

        It is announced at once, and from then on no charge is planned in its
        stretch; it takes the charger out when its minute comes. What cannot
        be let in changes nothing.
        """
        if disturbance.event_type is not DisturbanceType.CHARGER_OUTAGE:
            raise SimError(
                f"A {disturbance.event_type} cannot be let into this world:"
                " it lets in a charger outage only"
            )
        charger = self.chargers.get(disturbance.target_id)
        if charger is None:
            raise SimError(
                f"{disturbance.name} is out for {disturbance.target_id}, and no charger of"
                f" scenario {self.scenario.scenario_id} is called so"
            )
        if disturbance.duration_min <= 0.0:
            raise SimError(
                f"{disturbance.name} lasts no time, and nothing is out of service for no time"
            )
        if on_the_clock(disturbance.start_min) < on_the_clock(line.now):
            raise SimError(
                f"{disturbance.name} takes effect at {disturbance.start_min},"
                f" and the run is at {line.now}"
            )
        if disturbance.event_id in self.let_in:
            raise SimError(f"{disturbance.name} is let into the run already")
        self.now = line.now
        line.say(INJECTED, disturbance.event_id, self._of(disturbance, INJECTED))
        tag = line.label()
        line.later(
            EventDraft(
                disturbance.start_min, APPLIED, disturbance.event_id, self._of(disturbance, APPLIED)
            ),
            tag=tag,
        )
        line.later(
            EventDraft(
                disturbance.end_min, EXPIRED, disturbance.event_id, self._of(disturbance, EXPIRED)
            ),
            tag=tag,
        )
        self.let_in[disturbance.event_id] = disturbance
        charger.outages[disturbance.event_id] = Window(disturbance.start_min, disturbance.end_min)

    def to_json(self) -> Mapping[str, object]:
        return {
            "now": self.now,
            "decision": self.decision,
            "bookings": self.bookings,
            "vehicles": [self._written(vehicle) for vehicle in self.vehicles.values()],
            "tasks": [self._written_task(task) for task in self.tasks.values()],
            "chargers": [self._written_charger(charger) for charger in self.chargers.values()],
            "disturbances": [to_json(one) for one in self.let_in.values()],
        }

    def restore(self, data: object) -> None:
        """Read back what ``to_json`` wrote.

        Everything is read and looked at before anything is put in place: a
        state that cannot be read leaves the world as it was.
        """
        where = "the world of the run"
        saved = mapping(data, where)
        vehicles = [
            self._vehicle_back(one, count)
            for count, one in enumerate(
                sequence(field_of(saved, "vehicles", where), "the vehicles of the world"), 1
            )
        ]
        tasks = [
            self._task_back(one, count)
            for count, one in enumerate(
                sequence(field_of(saved, "tasks", where), "the tasks of the world"), 1
            )
        ]
        chargers = [
            self._charger_back(one, count)
            for count, one in enumerate(
                sequence(field_of(saved, "chargers", where), "the chargers of the world"), 1
            )
        ]
        let_in = [
            read(one, Disturbance, f"disturbance {count} let into the world")
            for count, one in enumerate(
                sequence(
                    field_of(saved, "disturbances", where), "the disturbances let into the world"
                ),
                1,
            )
        ]
        now = Minutes(number(field_of(saved, "now", where), "the minute of the world"))
        decision = whole(
            field_of(saved, "decision", where), "the decision point the world was last shown"
        )
        bookings = whole(field_of(saved, "bookings", where), "how many bookings the world has made")
        self._agrees(vehicles, tasks, chargers, let_in)
        self.now = now
        self.decision = decision
        self.bookings = bookings
        self.vehicles = {vehicle.vehicle_id: vehicle for vehicle in vehicles}
        self.tasks = {task.task_id: task for task in tasks}
        self.chargers = {charger.charger_id: charger for charger in chargers}
        self.let_in = {one.event_id: one for one in let_in}

    # --- what an action does -----------------------------------------------------------------

    def _work(self, action: Action, line: Line | None = None) -> Outcome | None:
        """What comes of `action`, worked out from the minute the run is at.

        With `line` it is done as well. The kernel does not look at the kind of
        an action; whether a world can do it is the world's to say.
        """
        if isinstance(action, GiveUp):
            return self._leave(action, line)
        if not isinstance(action, Assign):
            return Refused(
                f"this world cannot {action.kind}:"
                " it gives a task to a vehicle, or leaves a task without one"
            )
        vehicle = self.vehicles.get(action.vehicle_id)
        task = self.tasks.get(action.task_id)
        charger = None if action.charger_id is None else self.chargers.get(action.charger_id)
        missing = [
            named
            for named, absent in (
                (f"vehicle {action.vehicle_id}", vehicle is None),
                (f"task {action.task_id}", task is None),
                (
                    f"charger {action.charger_id}",
                    action.charger_id is not None and charger is None,
                ),
            )
            if absent
        ]
        if vehicle is None or task is None or (action.charger_id is not None and charger is None):
            return Refused(f"scenario {self.scenario.scenario_id} has no {', no '.join(missing)}")
        if task.status not in WAITING:
            return Refused(f"{task.name} is {task.status} and is not waiting to be given")
        found = work_out(
            vehicle,
            task.task,
            self.scenario.travel,
            charger,
            action.charge_to_kwh,
            not_before=self.now,
            queueing=self.queueing,
        )
        if isinstance(found, Refused):
            return found
        if line is not None:
            self._keep(vehicle, task, found, line)
        return found.assignment

    def _leave(self, action: GiveUp, line: Line | None) -> Outcome | None:
        """A task is left without a vehicle; it can no longer be given."""
        task = self.tasks.get(action.task_id)
        if task is None:
            return Refused(f"scenario {self.scenario.scenario_id} has no task {action.task_id}")
        if task.status not in WAITING:
            return Refused(f"{task.name} is {task.status} and is not waiting to be given")
        if action.reason not in UNASSIGNED_BECAUSE:
            return Refused(
                f"'{action.reason}' is not a reason to leave a task without a vehicle;"
                f" it is one of {', '.join(UNASSIGNED_BECAUSE)}"
            )
        if line is not None:
            line.say(
                UNASSIGNED,
                task.task_id,
                {"task_id": task.task_id, "vehicle_id": None, "reason": action.reason},
            )
            task.status = task.following(UNASSIGNED)
        return None

    def _keep(self, vehicle: VehicleRecord, task: TaskRecord, worked: Worked, line: Line) -> None:
        """Do what can be done: say it, keep it, and put on the queue all it will give rise to."""
        tag = line.label()
        known_before = task.status
        if worked.charge is None:
            worked = replace(worked, tag=tag)
        else:
            worked = replace(worked, tag=tag, charge=replace(worked.charge, way=line.label()))
        assignment = worked.assignment
        line.say(
            ASSIGNED,
            task.task_id,
            {
                "task_id": task.task_id,
                "vehicle_id": vehicle.vehicle_id,
                "plan_id": f"P{self.decision}",
                "plan_version": 1,
                "planned_start_min": assignment.start_min,
                "planned_finish_min": assignment.finish_min,
            },
        )
        task.status = task.following(ASSIGNED)
        task.vehicle_id = vehicle.vehicle_id
        task.planned_start_min = assignment.start_min
        task.planned_finish_min = assignment.finish_min
        if known_before is TaskStatus.PENDING:
            # It will be released while this vehicle holds it already, and that event says
            # which. The one put on the queue at the start is taken off; a tag that was
            # dropped is dropped for good, so the new one goes under another.
            held = _release_of(task.task_id, held=True)
            line.drop(_release_of(task.task_id))
            line.later(
                EventDraft(
                    task.task.release_min,
                    RELEASED,
                    task.task_id,
                    self._about(task, vehicle.vehicle_id),
                ),
                tag=held,
            )
        vehicle.work.append(worked)
        vehicle.when_free = worked.free
        if len(vehicle.work) == 1:
            vehicle.charger_id = _heading_for(vehicle)
        charge = worked.charge
        if charge is not None:
            self.bookings += 1
            self.chargers[charge.plan.charger_id].bookings.append(
                Booking(
                    f"R{self.bookings}",
                    vehicle.vehicle_id,
                    task.task_id,
                    Window(charge.plan.start_min, charge.plan.end_min),
                    charge.plan.energy_kwh,
                    1,
                )
            )
        self._queue(vehicle, worked, line)

    def _queue(self, vehicle: VehicleRecord, worked: Worked, line: Line) -> None:
        """Put on the queue every event the assignment will give rise to, each with all it will say.

        The way to the charger is labelled apart: an outage lets the vehicle
        finish it, and takes back all that was to come after.
        """
        assignment = worked.assignment
        who = vehicle.vehicle_id
        which = assignment.task_id
        task = self.tasks[which]

        def put(
            t_min: Minutes,
            type: str,
            entity: str,
            payload: Mapping[str, object],
            *,
            order: int = 0,
            tag: str = worked.tag,
        ) -> None:
            line.later(EventDraft(t_min, type, entity, payload), order, tag=tag)

        charge = worked.charge
        if charge is not None:
            if not charge.to_charger.is_nowhere:
                self._put_way(vehicle, charge.to_charger, TO_CHARGER, which, charge.way, put)
            plan = charge.plan
            put(
                plan.arrive_min,
                QUEUED,
                who,
                {
                    "vehicle_id": who,
                    "charger_id": plan.charger_id,
                    "queued_at_min": plan.arrive_min,
                    "queue_position": charge.place,
                },
            )
            put(
                plan.start_min,
                CHARGE_STARTED,
                who,
                {
                    "vehicle_id": who,
                    "charger_id": plan.charger_id,
                    "start_min": plan.start_min,
                    "wait_min": plan.wait_min,
                    "soc_before_pct": plan.soc_before_pct,
                    "planned_end_min": plan.end_min,
                },
                order=TAKING,
            )
            put(
                plan.end_min,
                CHARGE_ENDED,
                who,
                {
                    "vehicle_id": who,
                    "charger_id": plan.charger_id,
                    "start_min": plan.start_min,
                    "end_min": plan.end_min,
                    "energy_kwh": plan.energy_kwh,
                    "soc_before_pct": plan.soc_before_pct,
                    "soc_after_pct": plan.soc_after_pct,
                    "wait_min": plan.wait_min,
                    "reason": charge.ends_with,
                },
                order=FREEING,
            )
        if not worked.to_origin.is_nowhere:
            self._put_way(vehicle, worked.to_origin, EMPTY, which, worked.tag, put)
        put(
            assignment.start_min,
            STARTED,
            which,
            {"task_id": which, "vehicle_id": who, "start_min": assignment.start_min},
        )
        self._put_way(vehicle, worked.loaded, LOADED, which, worked.tag, put)
        put(assignment.finish_min, COMPLETED, which, self._done_of(task, worked))

    def _put_way(
        self,
        vehicle: VehicleRecord,
        way: Way,
        purpose: str,
        task_id: str,
        tag: str,
        put: Callable[..., None],
    ) -> None:
        """Tell that the vehicle sets out and arrives: the trajectory the browser interpolates."""
        who = vehicle.vehicle_id
        put(
            way.depart_min,
            DEPARTED,
            who,
            {
                "vehicle_id": who,
                "from_node": way.from_node,
                "to_node": way.to_node,
                "path": self._roads.way(way.from_node, way.to_node),
                "purpose": purpose,
                "depart_min": way.depart_min,
                "arrive_min": way.arrive_min,
                "soc_pct": vehicle.soc_pct_at(way.leaves_with_kwh),
            },
            tag=tag,
        )
        put(
            way.arrive_min,
            ARRIVED,
            who,
            {
                "vehicle_id": who,
                "node_id": way.to_node,
                "arrive_min": way.arrive_min,
                "soc_pct": vehicle.soc_pct_at(way.arrives_with_kwh),
                "distance_km": way.distance_km,
                "task_id": task_id,
            },
            tag=tag,
        )

    # --- what an event does ------------------------------------------------------------------

    def _run_started(self, event: EventDraft, line: Line) -> None:
        """The run begins.

        It is the first event of every run, and nothing has come to any entity yet.
        """

    def _idle_now(self, event: EventDraft, line: Line) -> None:
        """Told that a vehicle waits with nothing given, as every vehicle does as the run starts."""
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        vehicle.activity = vehicle.following(IDLE)

    def _released(self, event: EventDraft, line: Line) -> None:
        task = self._known(self.tasks, event, "task", STATUS_RULE)
        task.status = task.following(RELEASED)

    def _departed(self, event: EventDraft, line: Line) -> None:
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        carrying = event.payload.get("purpose") == "loaded"
        vehicle.activity = vehicle.following(DEPARTED, CARRIES if carrying else SETS_OUT)

    def _arrived(self, event: EventDraft, line: Line) -> None:
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        way = self._arriving(vehicle, event)
        activity = vehicle.following(ARRIVED)
        vehicle.activity = activity
        vehicle.stands = Standing(way.to_node, way.arrives_with_kwh, event.t)
        vehicle.on_the_way = None
        self._watch(vehicle, line)
        if not vehicle.work:
            self._rests(vehicle, line)

    def _started(self, event: EventDraft, line: Line) -> None:
        task = self._known(self.tasks, event, "task", STATUS_RULE)
        # What is the matter with the task is said first, then what is the matter with its vehicle.
        status = task.following(STARTED)
        vehicle = self._given_to(task)
        activity = vehicle.following(STARTED)
        task.status = status
        vehicle.activity = activity

    def _completed(self, event: EventDraft, line: Line) -> None:
        task = self._known(self.tasks, event, "task", STATUS_RULE)
        vehicle = self._given_to(task)
        worked = self._given(vehicle, event.type)
        # On the clock, as the kernel tells minutes apart: a task done at the
        # last minute of the shift is done in the shift.
        after_the_shift = on_the_clock(worked.assignment.finish_min) > on_the_clock(
            self.scenario.shift_length_min
        )
        status = task.following(COMPLETED, DONE_AFTER_SHIFT if after_the_shift else DONE)
        task.status = status
        self._watch(vehicle, line)
        vehicle.work.pop(0)
        vehicle.charger_id = _heading_for(vehicle)
        if not vehicle.work:
            self._rests(vehicle, line)

    def _queued(self, event: EventDraft, line: Line) -> None:
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        self._charging_of(vehicle, event)
        vehicle.activity = vehicle.following(QUEUED)

    def _charge_started(self, event: EventDraft, line: Line) -> None:
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        _, _, charger = self._charging_of(vehicle, event)
        activity = vehicle.following(CHARGE_STARTED)
        status = charger.following(CHARGE_STARTED)
        vehicle.activity = activity
        charger.status = status

    def _charge_ended(self, event: EventDraft, line: Line) -> None:
        vehicle = self._known(self.vehicles, event, "vehicle", ACTIVITY_RULE)
        worked, charge, charger = self._charging_of(vehicle, event)
        self._unplugged(vehicle, charger, worked.assignment.task_id, charge.charged_kwh)

    def _applied(self, event: EventDraft, line: Line) -> None:
        """An outage begins.

        The charger goes out, told of until the last outage on it ends, and
        what was promised on it in the stretch of this one is taken back.
        """
        disturbance = self._let_out(event)
        charger = self.chargers[disturbance.target_id]
        charger.status = charger.following(OUTAGE)
        line.say(
            OUTAGE,
            charger.charger_id,
            {"until_min": max(one.end_min for one in charger.outages.values())},
        )
        for vehicle in self.vehicles.values():
            for at, worked in enumerate(vehicle.work):
                charge = worked.charge
                if charge is not None and self._in_the_stretch(charge, charger, disturbance):
                    self._take_back_from(vehicle, at, charge, line)
                    break

    def _expired(self, event: EventDraft, line: Line) -> None:
        """The disturbance is over.

        The charger comes back when no outage on it is left: once, and not
        once more for every other one that ended at the same minute.
        """
        disturbance = self._let_out(event)
        charger = self.chargers[disturbance.target_id]
        del self.let_in[event.entity]
        del charger.outages[event.entity]
        if charger.status is ChargerStatus.OUT_OF_SERVICE and not charger.is_out(event.t):
            charger.status = charger.following(RESTORED)
            line.say(RESTORED, charger.charger_id, {"restored_min": event.t})

    # --- what follows an event at its minute -------------------------------------------------

    def _watch(self, vehicle: VehicleRecord, line: Line) -> None:
        """Say that the battery fell, when it fell to a level worse than the last said of it."""
        level = level_of(vehicle.soc_pct, vehicle.vehicle)
        fallen = fallen_to(vehicle.level, level)
        if fallen is not None:
            about: dict[str, object] = {"soc_pct": vehicle.soc_pct}
            if fallen is CRITICAL:
                about["reserve_pct"] = vehicle.vehicle.reserve_soc_pct
            else:
                about["threshold_pct"] = vehicle.vehicle.charge_threshold_pct
            line.say(fallen, vehicle.vehicle_id, about)
        vehicle.level = level

    def _rests(self, vehicle: VehicleRecord, line: Line) -> None:
        """Say that the vehicle is idle: it has been left with nothing given."""
        vehicle.activity = vehicle.following(IDLE)
        line.say(IDLE, vehicle.vehicle_id, self._idle_of(vehicle))

    def _cut(
        self, vehicle: VehicleRecord, charge: Charge, task_id: str, reason: str, line: Line
    ) -> None:
        """End a charge under way before its target, with what it has delivered so far."""
        charger = self.chargers[charge.plan.charger_id]
        delivered = charged_kwh(
            charger.charger.power_kw,
            Minutes(max(0.0, on_the_clock(self.now) - on_the_clock(charge.plan.start_min))),
        )
        soc_kwh = min(charge.charged_kwh, charge.to_charger.arrives_with_kwh + delivered)
        line.say(
            CHARGE_ENDED,
            vehicle.vehicle_id,
            {
                "vehicle_id": vehicle.vehicle_id,
                "charger_id": charger.charger_id,
                "start_min": charge.plan.start_min,
                "end_min": self.now,
                "energy_kwh": delivered,
                "soc_before_pct": charge.plan.soc_before_pct,
                "soc_after_pct": vehicle.soc_pct_at(soc_kwh),
                "wait_min": charge.plan.wait_min,
                "reason": reason,
            },
        )
        self._unplugged(vehicle, charger, task_id, soc_kwh)

    def _unplugged(
        self, vehicle: VehicleRecord, charger: ChargerRecord, task_id: str, soc_kwh: float
    ) -> None:
        """What ``charge.ended`` does, looked up before anything is altered.

        What was last said of the battery is set by what is in it now. A
        battery is said to have fallen to a level once, and not at every stop
        until it is charged: so from the charge on, it can be said so again.
        """
        activity = vehicle.following(CHARGE_ENDED)
        status = charger.following(CHARGE_ENDED)
        self._booking_of(vehicle.vehicle_id, charger, task_id).status = BookingStatus.COMPLETED
        vehicle.activity = activity
        charger.status = status
        vehicle.charger_id = None
        vehicle.stands = Standing(charger.node_id, soc_kwh, self.now)
        vehicle.level = level_of(vehicle.soc_pct, vehicle.vehicle)

    def _take_back_from(self, vehicle: VehicleRecord, first: int, hit: Charge, line: Line) -> None:
        """Take back a vehicle's work from its `first` on.

        The tasks are released again for the policy. The charger promised for
        the charge of that work (`hit`) is let go, and every task after it is
        taken back too, since each was planned from where the one before would
        have left the vehicle.

        A vehicle that has set out is left to arrive: the way it is on is kept
        until then, and nothing else of what it was to do. That is the way to
        the charger of `hit` when the vehicle is on it, and otherwise a way it
        was left on by an earlier take-back.
        """
        on_the_way = vehicle.on_the_way
        driving_to_hit = (
            first == 0 and on_the_way is None and vehicle.activity is Activity.MOVING_EMPTY
        )
        if driving_to_hit:
            vehicle.on_the_way = on_the_way = hit.to_charger
        for count, worked in enumerate(vehicle.work[first:]):
            # The vehicle is at the first work only: all the rest it never came to.
            at_it = first == 0 and count == 0
            charge = worked.charge
            task_id = worked.assignment.task_id
            line.drop(worked.tag)
            if charge is not None and not (driving_to_hit and at_it):
                line.drop(charge.way)
            if at_it and vehicle.activity is Activity.CHARGING:
                self._cut(vehicle, hit, task_id, CHARGER_OUTAGE, line)
            elif charge is not None:
                self._drop_charge(
                    vehicle,
                    charge,
                    task_id,
                    # The charge the outage lies over is gone for the outage; the others
                    # because the plan they were part of is taken back.
                    CHARGER_OUTAGE if charge is hit else PLAN_SUPERSEDED,
                    line,
                    # The vehicle is on this charge now only when it is the work it is at.
                    waiting=at_it,
                )
            # Said again here and now; its release, if still to come, is taken off the queue.
            line.drop(_release_of(task_id))
            line.drop(_release_of(task_id, held=True))
            task = self.tasks[task_id]
            task.status = task.following(RELEASED, TAKEN_BACK)
            task.vehicle_id = None
            task.planned_start_min = None
            task.planned_finish_min = None
            line.say(RELEASED, task_id, self._about(task, vehicle.vehicle_id))
        del vehicle.work[first:]
        if first == 0:
            vehicle.charger_id = None
        if vehicle.work:
            vehicle.when_free = vehicle.work[-1].free
        elif on_the_way is not None:
            # Still on its way: free where it arrives, with what it arrives with.
            vehicle.when_free = Standing(
                on_the_way.to_node, on_the_way.arrives_with_kwh, on_the_way.arrive_min
            )
        else:
            vehicle.when_free = Standing(vehicle.stands.node_id, vehicle.stands.soc_kwh, self.now)
        if not vehicle.work and on_the_way is None:
            self._rests(vehicle, line)

    def _drop_charge(
        self,
        vehicle: VehicleRecord,
        charge: Charge,
        task_id: str,
        reason: str,
        line: Line,
        *,
        waiting: bool,
    ) -> None:
        """Drop a charge before it began: the reservation goes, and the vehicle waits no longer.

        `waiting` when the vehicle was on this charge now: at the charger, or
        on its way. Otherwise the charge was of a task further on, which the
        vehicle never came to.
        """
        charger = self.chargers[charge.plan.charger_id]
        # Looked up before anything is altered; a vehicle not on this charge is left as it is.
        activity = vehicle.following(CHARGE_CANCELLED) if waiting else vehicle.activity
        self._booking_of(vehicle.vehicle_id, charger, task_id).status = BookingStatus.CANCELLED
        vehicle.activity = activity
        line.say(
            CHARGE_CANCELLED,
            vehicle.vehicle_id,
            {
                "vehicle_id": vehicle.vehicle_id,
                "charger_id": charger.charger_id,
                "cancelled_at_min": self.now,
                "reservation_start_min": charge.plan.start_min,
                "reason": reason,
            },
        )

    # --- the entities an event is about ------------------------------------------------------

    def _known[E](self, records: Mapping[str, E], event: EventDraft, kind: str, rule: str) -> E:
        """The entity an event is about, when the scenario has it."""
        found = records.get(event.entity)
        if found is None:
            raise IllegalTransition(
                f"{kind} {event.entity}",
                rule,
                f"there is no such {kind} in scenario {self.scenario.scenario_id}",
            )
        return found

    def _given(self, vehicle: VehicleRecord, told: str) -> Worked:
        """The work of a vehicle whose events are happening."""
        if not vehicle.work:
            raise IllegalTransition(
                vehicle.name, ACTIVITY_RULE, f"it is told of {told} and has been given nothing"
            )
        return vehicle.work[0]

    def _given_to(self, task: TaskRecord) -> VehicleRecord:
        """The vehicle a task has been given to."""
        if task.vehicle_id is None:
            raise IllegalTransition(task.name, STATUS_RULE, "it has been given to no vehicle")
        return self.vehicles[task.vehicle_id]

    def _charging_of(
        self, vehicle: VehicleRecord, event: EventDraft
    ) -> tuple[Worked, Charge, ChargerRecord]:
        """The charge of the work a vehicle is doing, and the charger it is on."""
        worked = self._given(vehicle, event.type)
        charge = _charging(worked)
        return worked, charge, self.chargers[charge.plan.charger_id]

    def _booking_of(self, vehicle_id: str, charger: ChargerRecord, task_id: str) -> Booking:
        """The charger's booking for a task of a vehicle."""
        for booking in charger.active():
            if booking.vehicle_id == vehicle_id and booking.task_id == task_id:
                return booking
        raise IllegalTransition(
            charger.name,
            RESERVATION_RULE,
            f"it keeps nothing for task {task_id} of vehicle {vehicle_id}",
        )

    def _let_out(self, event: EventDraft) -> Disturbance:
        """The disturbance an event of a disturbance is about."""
        disturbance = self.let_in.get(event.entity)
        if disturbance is None:
            raise SimError(
                f"{event.type} is told of {event.entity}, which was not let into the run"
            )
        return disturbance

    def _arriving(self, vehicle: VehicleRecord, event: EventDraft) -> Way:
        """The way a vehicle is on when it is told it arrived.

        Told by what it is doing: carrying a task, or going empty; and, going
        empty, by whether it has come to the charger of its charge. A vehicle
        on its way to a charger that was taken from it has nothing left to be
        told by, but that way.
        """
        if vehicle.on_the_way is not None:
            return vehicle.on_the_way
        worked = self._given(vehicle, event.type)
        if vehicle.activity is Activity.MOVING_LOADED:
            return worked.loaded
        charge = worked.charge
        if charge is not None and event.payload.get("node_id") == charge.to_charger.to_node:
            return charge.to_charger
        return worked.to_origin

    def _in_the_stretch(
        self, charge: Charge, charger: ChargerRecord, disturbance: Disturbance
    ) -> bool:
        """True when a charge kept on `charger` shares a minute with the disturbance's stretch.

        Minutes are compared on the clock, as events are: a charge that ends
        at the minute the outage begins is over before it, and one that begins
        then is not.
        """
        plan = charge.plan
        return (
            plan.charger_id == charger.charger_id
            and on_the_clock(plan.start_min) < on_the_clock(disturbance.end_min)
            and on_the_clock(plan.end_min) > on_the_clock(disturbance.start_min)
        )

    # --- how things are said -----------------------------------------------------------------

    def _about(self, task: TaskRecord, vehicle_id: str | None) -> dict[str, object]:
        known = task.task
        return {
            "task_id": known.task_id,
            "vehicle_id": vehicle_id,
            "origin_node": known.origin_node,
            "destination_node": known.destination_node,
            "release_min": known.release_min,
            "deadline_min": known.deadline_min,
            "priority": known.priority,
        }

    def _idle_of(self, vehicle: VehicleRecord) -> dict[str, object]:
        """What is said of a vehicle left with nothing to do.

        Idle from the minute it is said so: a vehicle that waited at a charger
        stood there from earlier, and was not idle.
        """
        return {
            "vehicle_id": vehicle.vehicle_id,
            "node_id": vehicle.stands.node_id,
            "since_min": self.now,
            "soc_pct": vehicle.soc_pct,
        }

    def _done_of(self, task: TaskRecord, worked: Worked) -> dict[str, object]:
        known = task.task
        assignment = worked.assignment
        return {
            "task_id": known.task_id,
            "vehicle_id": assignment.vehicle_id,
            "start_min": assignment.start_min,
            "finish_min": assignment.finish_min,
            "deadline_min": known.deadline_min,
            "tardiness_min": assignment.tardiness_min,
            "on_time": assignment.on_time,
            "energy_kwh": known.energy_kwh,
        }

    def _of(self, disturbance: Disturbance, stage: str) -> dict[str, object]:
        """What the events of a disturbance say of it: what it is, and when."""
        about: dict[str, object] = {
            "disturbance_id": disturbance.event_id,
            "event_type": disturbance.event_type,
            "target_id": disturbance.target_id,
            "magnitude": disturbance.magnitude,
            "unit": disturbance.unit,
        }
        if stage == APPLIED:
            return about | {
                "start_min": disturbance.start_min,
                "duration_min": disturbance.duration_min,
            }
        if stage == EXPIRED:
            return about | {"end_min": disturbance.end_min}
        return about | {"apply_at_min": disturbance.start_min}

    def _view_of(self, vehicle: VehicleRecord) -> VehicleView:
        return VehicleView(
            vehicle.state_when_free(),
            vehicle.activity,
            vehicle.task_id,
            vehicle.stands.node_id,
            vehicle.soc_pct,
            vehicle.quality,
        )

    def _view_of_charger(self, charger: ChargerRecord) -> ChargerView:
        return ChargerView(
            charger.charger,
            charger.status,
            charger.busy_until_min(),
            tuple(
                Reservation(booking.vehicle_id, booking.window, booking.energy_kwh)
                for booking in charger.active()
            ),
            tuple(charger.outages.values()),
        )

    # --- saved, and read back ----------------------------------------------------------------

    def _written(self, vehicle: VehicleRecord) -> dict[str, object]:
        return {
            "vehicle_id": vehicle.vehicle_id,
            "activity": vehicle.activity,
            "stands": to_json(vehicle.stands),
            "when_free": to_json(vehicle.when_free),
            "charger_id": vehicle.charger_id,
            "quality": vehicle.quality,
            "level": vehicle.level,
            "work": [to_json(one) for one in vehicle.work],
            "on_the_way": None if vehicle.on_the_way is None else to_json(vehicle.on_the_way),
        }

    def _written_task(self, task: TaskRecord) -> dict[str, object]:
        return {
            "task_id": task.task_id,
            "status": task.status,
            "vehicle_id": task.vehicle_id,
            "planned_start_min": task.planned_start_min,
            "planned_finish_min": task.planned_finish_min,
        }

    def _written_charger(self, charger: ChargerRecord) -> dict[str, object]:
        return {
            "charger_id": charger.charger_id,
            "status": charger.status,
            "bookings": [to_json(one) for one in charger.bookings],
            "outages": {name: to_json(window) for name, window in charger.outages.items()},
        }

    def _vehicle_back(self, item: object, count: int) -> VehicleRecord:
        place = f"vehicle {count} of the world"
        one = mapping(item, place)
        vehicle_id = taken(one, "vehicle_id", text, place)
        known = self.vehicles.get(vehicle_id)
        if known is None:
            raise BrokenState(
                f"{vehicle_id} is the vehicle_id of {place}, and is no vehicle of scenario"
                f" {self.scenario.scenario_id}"
            )
        return VehicleRecord(
            known.vehicle,
            activity=taken(one, "activity", _member(Activity), place),
            stands=taken(one, "stands", _as(Standing), place),
            when_free=taken(one, "when_free", _as(Standing), place),
            charger_id=taken(one, "charger_id", _maybe(text), place),
            quality=taken(one, "quality", _member(QualityStatus), place),
            level=taken(one, "level", _member(ChargeLevel), place),
            work=[
                read(given, Worked, f"work {at} given to {place}")
                for at, given in enumerate(
                    sequence(field_of(one, "work", place), f"the work of {place}"), 1
                )
            ],
            on_the_way=taken(one, "on_the_way", _maybe(_as(Way)), place),
        )

    def _task_back(self, item: object, count: int) -> TaskRecord:
        place = f"task {count} of the world"
        one = mapping(item, place)
        task_id = taken(one, "task_id", text, place)
        known = self.tasks.get(task_id)
        if known is None:
            raise BrokenState(
                f"{task_id} is the task_id of {place}, and is no task of scenario"
                f" {self.scenario.scenario_id}"
            )
        return TaskRecord(
            known.task,
            status=taken(one, "status", _member(TaskStatus), place),
            vehicle_id=taken(one, "vehicle_id", _maybe(text), place),
            planned_start_min=taken(one, "planned_start_min", _maybe(_minute), place),
            planned_finish_min=taken(one, "planned_finish_min", _maybe(_minute), place),
        )

    def _charger_back(self, item: object, count: int) -> ChargerRecord:
        place = f"charger {count} of the world"
        one = mapping(item, place)
        charger_id = taken(one, "charger_id", text, place)
        known = self.chargers.get(charger_id)
        if known is None:
            raise BrokenState(
                f"{charger_id} is the charger_id of {place}, and is no charger of scenario"
                f" {self.scenario.scenario_id}"
            )
        return ChargerRecord(
            known.charger,
            status=taken(one, "status", _member(ChargerStatus), place),
            bookings=[
                read(kept, Booking, f"booking {at} of {place}")
                for at, kept in enumerate(
                    sequence(field_of(one, "bookings", place), f"the bookings of {place}"), 1
                )
            ],
            outages=read(
                field_of(one, "outages", place),
                dict[str, Window],
                f"the outages of {place}",
            ),
        )

    def _agrees(
        self,
        vehicles: list[VehicleRecord],
        tasks: list[TaskRecord],
        chargers: list[ChargerRecord],
        let_in: list[Disturbance],
    ) -> None:
        """That what was saved holds together.

        The entities are those of the scenario, and what one of them names is
        there.
        """
        scenario = self.scenario.scenario_id
        if (
            [one.vehicle_id for one in vehicles] != list(self.vehicles)
            or [one.task_id for one in tasks] != list(self.tasks)
            or [one.charger_id for one in chargers] != list(self.chargers)
        ):
            raise BrokenState(
                f"the vehicles, the tasks or the chargers of the world are not those of scenario"
                f" {scenario}, each once and in its order"
            )
        by_vehicle = {one.vehicle_id: one for one in vehicles}
        by_task = {one.task_id: one for one in tasks}
        by_charger = {one.charger_id: one for one in chargers}
        for vehicle in vehicles:
            who = f"vehicle {vehicle.vehicle_id}"
            self._names(vehicle.charger_id, by_charger, f"the charger_id of {who}", "charger")
            if vehicle.on_the_way is not None and vehicle.activity is not Activity.MOVING_EMPTY:
                raise BrokenState(
                    f"{who} is said to be on its way to a charger that was taken from it,"
                    f" and is {vehicle.activity}"
                )
            for worked in vehicle.work:
                assignment = worked.assignment
                what = f"the work given to {who} for task {assignment.task_id}"
                if assignment.vehicle_id != vehicle.vehicle_id:
                    raise BrokenState(f"{what} is said to be for vehicle {assignment.vehicle_id}")
                self._names(assignment.task_id, by_task, what, "task")
                self._names(assignment.charger_id, by_charger, what, "charger")
                if (assignment.charge is None) is not (worked.charge is None):
                    raise BrokenState(
                        f"{what} is planned with a charge and kept without one,"
                        " or the other way round"
                    )
        for task in tasks:
            self._names(
                task.vehicle_id, by_vehicle, f"the vehicle_id of task {task.task_id}", "vehicle"
            )
        for charger in chargers:
            for booking in charger.bookings:
                kept = f"booking {booking.booking_id}"
                self._names(booking.vehicle_id, by_vehicle, f"the vehicle_id of {kept}", "vehicle")
                self._names(booking.task_id, by_task, f"the task_id of {kept}", "task")
        out_for = {one.event_id: one for one in let_in}
        if len(out_for) != len(let_in):
            raise BrokenState("two disturbances let into the world share an identifier")
        for charger in chargers:
            for event_id in charger.outages:
                one = out_for.get(event_id)
                if one is None or one.target_id != charger.charger_id:
                    raise BrokenState(
                        f"{charger.name} is said to be out of service for {event_id},"
                        " which was not let in for it"
                    )
            for one in let_in:
                if one.target_id == charger.charger_id and one.event_id not in charger.outages:
                    raise BrokenState(
                        f"{one.name} is let in, and {charger.name} is not said to be"
                        " out of service for it"
                    )

    def _names(self, value: str | None, known: Mapping[str, object], what: str, kind: str) -> None:
        if value is not None and value not in known:
            raise BrokenState(
                f"{value} is named by {what}, and is no {kind} of scenario"
                f" {self.scenario.scenario_id}"
            )


_TOLD: Mapping[str, Callable[[FleetWorld, EventDraft, Line], None]] = {
    RUN_STARTED: FleetWorld._run_started,
    RELEASED: FleetWorld._released,
    DEPARTED: FleetWorld._departed,
    ARRIVED: FleetWorld._arrived,
    IDLE: FleetWorld._idle_now,
    STARTED: FleetWorld._started,
    COMPLETED: FleetWorld._completed,
    QUEUED: FleetWorld._queued,
    CHARGE_STARTED: FleetWorld._charge_started,
    CHARGE_ENDED: FleetWorld._charge_ended,
    APPLIED: FleetWorld._applied,
    EXPIRED: FleetWorld._expired,
}
"""The events the world is told of as they happen, by what each does."""


def _during(disturbance: Disturbance, at_min: Minutes) -> bool:
    """True when `disturbance` is in effect at `at_min`, the two told apart on the clock."""
    return (
        on_the_clock(disturbance.start_min)
        <= on_the_clock(at_min)
        < on_the_clock(disturbance.end_min)
    )


def _release_of(task_id: str, *, held: bool = False) -> str:
    """Under what the release of a task is put on the queue, so that it can be taken off.

    ``held`` for the release of a task that was given to a vehicle before it is
    released: that event is put on the queue again, to say which vehicle holds
    the task, and so goes under another tag.
    """
    return f"release:{task_id}:held" if held else f"release:{task_id}"


def _heading_for(vehicle: VehicleRecord) -> str | None:
    """The charger the vehicle is on its way to, waits at or is plugged into.

    That of the charge of the first work it has been given. It has not begun:
    the vehicle has only just been given that work, or the work before it is
    over.
    """
    if not vehicle.work or vehicle.work[0].charge is None:
        return None
    return vehicle.work[0].charge.plan.charger_id


def _charging(worked: Worked) -> Charge:
    """The charge an assignment was to begin with."""
    if worked.charge is None:
        raise IllegalTransition(
            f"task {worked.assignment.task_id}",
            ACTIVITY_RULE,
            "its plan has it begin without a charge",
        )
    return worked.charge


def _member(kind: type[Enum]) -> Callable[[object, str], Any]:
    return lambda value, what: one_of(value, kind, what)


def _as(shape: type[Any]) -> Callable[[object, str], Any]:
    return lambda value, what: read(value, shape, what)


def _maybe(how: Callable[[object, str], Any]) -> Callable[[object, str], Any]:
    return lambda value, what: None if value is None else how(value, what)


def _minute(value: object, what: str) -> Minutes:
    return Minutes(number(value, what))
