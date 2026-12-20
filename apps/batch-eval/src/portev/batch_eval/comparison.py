"""Paired, read-only experiments. No worker globals, commands or database handles."""

from __future__ import annotations

import csv
from collections.abc import Callable
from dataclasses import asdict, replace
from functools import cache
from pathlib import Path
from time import perf_counter
from typing import Any

from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.dispatch import make
from portev.dispatch.rolling import LOOKAHEAD_MIN, scored
from portev.domain import Minutes
from portev.eval.summary import evaluate
from portev.persistence.pack import read_pack
from portev.sim import (
    Assignment,
    DecisionContext,
    Disturbance,
    DisturbanceType,
    Event,
    EventDraft,
    FleetWorld,
    Line,
    Observation,
    SimEngine,
    SimScenario,
    load_scenario,
)
from portev.sim.fleet import APPLIED, EXPIRED

PACK = Path("docs") / "数据集"
VERSION = "1.0"
Row = dict[str, Any]


class PrefixConflict(Exception):
    """An event or decision before the branch was different."""


@cache
def scenarios() -> dict[str, Row]:
    return contracts_from_pack(read_pack(PACK))


def rows(name: str, sid: str) -> list[dict[str, str]]:
    with (PACK / f"{name}.csv").open(encoding="utf-8-sig", newline="") as file:
        return [r for r in csv.DictReader(file) if r["scenario_id"] == sid]


class ExperimentWorld(FleetWorld):
    def __init__(self, scenario: SimScenario):
        super().__init__(scenario)
        self.replans: list[Row] = []
        self.applied = False

    def inject(self, disturbance: Disturbance, line: Line, *, surprise: bool = True) -> None:
        super().inject(disturbance, line, surprise=surprise)

    def queued_work(self) -> set[str]:
        return {w.assignment.task_id for v in self.vehicles.values() for w in v.work}

    def advance(self, event: EventDraft, line: Line) -> None:
        if event.type not in (APPLIED, EXPIRED):
            super().advance(event, line)
            return
        disturbance = self.let_in[event.entity]
        if event.type == EXPIRED and disturbance.event_type == DisturbanceType.URGENT_TASK_SURGE:
            super().advance(event, line)
            return
        self.applied = True
        before = self.queued_work()
        existing = set(self.tasks)
        super().advance(event, line)
        direct = before - self.queued_work()
        locked = self.locked_task_ids() & self.queued_work()
        self.reopen_unstarted(line)
        retained = self.queued_work()
        self.replans.append(
            {
                "t": event.t,
                "phase": event.type,
                "event_id": event.entity,
                "cause": disturbance.event_type.value,
                "road_factor": self.travel_multiplier(),
                "released": sorted(before - retained),
                "direct": sorted(direct),
                "reopened": sorted(before - retained - direct),
                "locked": sorted(locked),
                "retained": sorted(retained),
                "introduced": sorted(self.tasks.keys() - existing),
                "assignments": [],
                "releases": [],
                "cancellations": [],
            }
        )


class ExperimentPolicy:
    def __init__(self, world: ExperimentWorld, branch: bool, left: bool):
        self.world = world
        self.branch = branch
        self.left = left
        self.initial = make("fcfs_baseline" if left and not branch else "rolling_heuristic")
        self.fallback = make("fcfs_baseline")
        self.name = self.initial.name
        self.version = self.initial.version

    @property
    def current(self):
        return self.fallback if self.branch and self.left and self.world.applied else self.initial

    def decide(self, obs: Observation, ctx: DecisionContext):
        if self.branch:
            visible = {
                key: view
                for key, view in obs.tasks.items()
                if view.task.release_min <= obs.now + LOOKAHEAD_MIN
            }
            obs = replace(obs, tasks=visible)
        return self.current.decide(obs, ctx)


def link_replans(events: list[Event], audits: list[Row]) -> None:
    """Link only affected tasks, including later decisions. Sequence breaks same-time ties."""
    index = {(a["event_id"], a["phase"]): a for a in audits}
    pending: dict[str, Row] = {}
    for event in events:
        if audit := index.get((event.entity, event.type)):
            audit["seq"] = event.seq
            for task in audit["released"] + audit["introduced"]:
                pending[task] = audit
        elif event.type == "task.assigned" and event.entity in pending:
            pending.pop(event.entity)["assignments"].append(event.seq)
        elif event.type == "task.released" and event.entity in pending:
            # FleetWorld emits the booking cancellation just before its release.
            previous = events[event.seq - 2]
            audit = pending[event.entity]
            if event.entity in audit["released"]:
                audit.setdefault("releases", []).append(event.seq)
                if (
                    previous.type == "charge.cancelled"
                    and previous.entity == event.payload["vehicle_id"]
                ):
                    audit["cancellations"].append(previous.seq)
    for audit in audits:
        audit["assigned"] = [events[i - 1].entity for i in audit["assignments"]]
        audit["cancelled"] = len(audit["cancellations"])


def option(world: ExperimentWorld, plan: Assignment) -> Row:
    task = world.tasks[plan.task_id].task
    return {
        "vehicle": plan.vehicle_id,
        "task": plan.task_id,
        "charger": plan.charger_id,
        "late": plan.tardiness_min,
        "wait": plan.charge_wait_min,
        "energy": plan.energy_kwh,
        "finish": plan.finish_min,
        "priority": task.priority,
        "soc": plan.soc_after_pct,
        "score": scored(task, plan)[0],
    }


def trace(
    s: SimScenario,
    seed: int,
    event: Disturbance | None,
    branch: bool,
    left: bool,
    cancelled: Callable[[], bool],
) -> Row:
    world = ExperimentWorld(s)
    policy = ExperimentPolicy(world, branch, left)
    engine = SimEngine.load(s, world, policy, run_id="comparison", seed=seed, config=None)
    events: list[Event] = []
    timings = []
    scores = []
    decisions = []
    while not engine.outcome:
        if cancelled():
            raise TimeoutError
        start = perf_counter()
        step = engine.step_to()
        elapsed = perf_counter() - start
        first = not events
        events.extend(step.events)
        if step.decisions or any(v.type == APPLIED for v in step.events):
            timings.append([step.now, len(step.decisions), round(elapsed * 1000, 3)])
        assignments = {
            e.entity: e.seq for e in step.events if e.type in ("task.assigned", "task.unassigned")
        }
        for d in step.decisions:
            seq = assignments.get(d.task_id or "", step.events[-1].seq)
            decisions.append({**d.to_json(), "event_seq": seq, "policy": policy.current.name})
            if isinstance(d.outcome, Assignment) and policy.current.name == "rolling_heuristic":
                choices = [d.outcome] + [
                    c.outcome for c in d.candidates if isinstance(c.outcome, Assignment)
                ]
                scores.append(
                    {"t": d.t, "seq": seq, "options": [option(world, o) for o in choices]}
                )
        if first and event:
            events.extend(engine.inject(event))
    link_replans(events, world.replans)
    result = evaluate(s, events, run_id="comparison", policy=policy.current.name, seed=seed)
    energy = {r.task_id: r.energy_kwh for r in result.tasks if r.is_done}

    def encode(e: Event) -> Row:
        payload = dict(e.payload)
        if e.type == "charge.cancelled" and e.seq < len(events):
            released = events[e.seq]
            if released.type == "task.released":
                payload["task_id"] = released.entity
        if e.type == "task.completed":
            payload["with_travel_kwh"] = energy[e.entity]
        return {"seq": e.seq, "t": e.t, "k": e.type, "id": e.entity, "p": payload}

    return {
        "events": [encode(e) for e in events],
        "decisions": decisions,
        "timings": timings,
        "scores": scores,
        "replans": world.replans,
        "summary": result.summary.to_json(),
        "initial": policy.name,
        "method": policy.current.name,
        "version": policy.version,
    }


def check_prefix(left: Row, right: Row) -> None:
    def prefix(side: Row):
        boundary = next(e["seq"] for e in side["events"] if e["k"] == APPLIED)
        return side["events"][: boundary - 1], [
            d for d in side["decisions"] if d["event_seq"] < boundary
        ]

    if prefix(left) != prefix(right):
        raise PrefixConflict


def compare(
    sid: str = "S006",
    seed: int = 42,
    kind: int = 1,
    at: int = 130,
    count: int = 5,
    mode: str = "dual",
    charger: int = 3,
    *,
    cancelled: Callable[[], bool] = lambda: False,
) -> Row:
    catalog = scenarios()
    if sid not in catalog:
        raise KeyError(sid)
    branch = mode == "branch"
    if branch and kind < 0:
        raise ValueError("A branch requires a disturbance")
    s = load_scenario({**catalog[sid], "seed": seed})
    event = None
    if kind >= 0:
        source = load_scenario(catalog["S006"]).disturbances[kind]
        target = {0: f"{sid}-C{charger:02d}", 3: f"{sid}-V07"}.get(kind, source.target_id)
        event = replace(
            source,
            event_id=sid + "-LIVE",
            start_min=Minutes(at),
            target_id=target,
            magnitude=float(count) if kind == 1 else source.magnitude,
        )
    left = trace(s, seed, event, branch, True, cancelled)
    right = trace(s, seed, event, branch, False, cancelled)
    if branch:
        check_prefix(left, right)
    return {
        "version": VERSION,
        "sid": sid,
        "seed": seed,
        "mode": mode,
        "source": "current-engine",
        "window_min": LOOKAHEAD_MIN if branch else None,
        "rule": "reopen_unstarted" if event else "standard",
        "event": {**asdict(event), "end_min": event.end_min} if event else None,
        "left": left,
        "right": right,
        "nodes": rows("nodes", sid),
        "edges": rows("network_edges", sid),
        "chargers": rows("chargers", sid),
    }
