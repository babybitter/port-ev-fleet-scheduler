"""The rolling heuristic: look ahead twenty minutes, score every way, take the best.

Ported from the prototype: which ways are looked at for a task and a vehicle
(``_candidate_options``), what a way is worth (``_candidate_score``) and the
look-ahead loop that gives one task at a time (``_simulate``), all of
``prototype/engine.py``.

- Of the tasks waiting to be given, those released within twenty minutes of
  the one released first are in the window. The others are not looked at until
  the window has nothing left.
- For a task and a vehicle, the way straight to the task is looked at whenever
  it can be done, whatever the charge of the battery. The ways by each charger
  are looked at as well when the battery, as the vehicle will be when it is
  free, is within ten points above its charge threshold or under it, and when
  the straight way cannot be done.
- A way is worth ``weight x minutes late + 0.55 x minutes waited at the
  charger + 0.04 x kilowatt hours + 0.005 x the minute it finishes - bonus``,
  the weight 4, 2 or 1 and the bonus 2, 1 or 0 for a task of priority 1, 2 or
  3. The lower the better.
- Of everything in the window, the best is taken; a tie goes to the earlier
  finish, then to the lower charger number, vehicle number and task number.
- One task is asked for at a time. The kernel gives it and asks again at the
  same decision point, so that every task is given against the run as it
  stands after the tasks before it.
- A window in which no vehicle can do any task: the task released first is
  left without one.

The kernel works each way out (``portev.sim.plans``); the policy only chooses.
What the choice was made over goes with it to the kernel, so that it can be
explained later: the next best of the whole window, the best other way for the
task taken, and the best other task for the vehicle that took it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

from portev.dispatch.fcfs import asked, first_come_first_served
from portev.dispatch.registry import register
from portev.domain import Minutes, Percent, Task
from portev.sim import (
    Action,
    Assign,
    Assignment,
    Candidate,
    DecisionContext,
    GiveUp,
    Observation,
    TaskView,
    VehicleView,
)

LOOKAHEAD_MIN = Minutes(20.0)
"""How far ahead of the first task waiting the window reaches."""
NEAR_THE_THRESHOLD = Percent(10.0)
"""How far above its charge threshold a battery still has the chargers looked at for it."""
LATE_BY_PRIORITY = {1: 4.0, 2: 2.0, 3: 1.0}
"""What a minute late is worth, by the priority of the task."""
BONUS_BY_PRIORITY = {1: 2.0, 2: 1.0, 3: 0.0}
"""What is taken off the score for the priority of the task."""
WAITED = 0.55
"""What a minute waited at a charger is worth."""
USED = 0.04
"""What a kilowatt hour used is worth."""
FINISHING = 0.005
"""What the minute a way finishes at is worth."""
SAID_AT = 3
"""The decimals the score and the minutes are told to in a rationale."""

Score = tuple[float, float, str, str, str]
"""What ways are ranked by: score, finish, charger, vehicle, task."""


@dataclass(frozen=True, slots=True)
class Way:
    """One task that one vehicle could do one way, and what the heuristic makes of it."""

    score: Score
    ask: Assign
    plan: Assignment


def scored(task: Task, plan: Assignment) -> Score:
    """What the heuristic makes of a way: the lower the better, and no two ways alike."""
    late = max(0.0, plan.finish_min - task.deadline_min)
    priority = task.priority
    return (
        LATE_BY_PRIORITY.get(priority, 1.0) * late
        + WAITED * plan.charge_wait_min
        + USED * plan.energy_kwh
        + FINISHING * plan.finish_min
        - BONUS_BY_PRIORITY.get(priority, 0.0),
        plan.finish_min,
        plan.charger_id or "",
        plan.vehicle_id,
        task.task_id,
    )


def in_the_window(waiting: Sequence[TaskView]) -> list[TaskView]:
    """Of the tasks waiting to be given, in the order they are to be given, those in the window.

    The window reaches twenty minutes ahead of the first of them; none when
    nothing waits.
    """
    if not waiting:
        return []
    first = waiting[0].task.release_min
    return [view for view in waiting if view.task.release_min <= first + LOOKAHEAD_MIN]


@register("rolling_heuristic")
class RollingHeuristic:
    """The rolling heuristic of the prototype, as a policy of the kernel."""

    name = "rolling_heuristic"
    version = "1.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        window = in_the_window(first_come_first_served(obs.tasks.values()))
        if not window:
            return ()

        ways: list[Way] = []
        refused: dict[str, list[Candidate]] = defaultdict(list)
        for task in window:
            for vehicle_id in sorted(obs.vehicles):
                self._ways_of(obs, obs.vehicles[vehicle_id], task, ctx, ways, refused)

        if not ways:
            first = window[0]
            looked_at = refused[first.task_id]
            ctx.consider(*looked_at)
            return (
                GiveUp(
                    first.task_id,
                    "no_feasible_vehicle",
                    f"no vehicle can do any of the {len(window)} tasks in the window:"
                    f" {len(looked_at)} ways looked at for {first.task_id} alone, and none can",
                ),
            )

        ways.sort(key=lambda way: way.score)
        best, *rest = ways
        ctx.consider(*self._chosen_over(best, rest))
        return (replace(best.ask, rationale=self._why(best, len(window), len(ways))),)

    def _ways_of(
        self,
        obs: Observation,
        vehicle: VehicleView,
        task: TaskView,
        ctx: DecisionContext,
        ways: list[Way],
        refused: dict[str, list[Candidate]],
    ) -> None:
        """Look up what it would take `vehicle` to do `task`, and file what comes of it."""
        straight = Assign(vehicle.vehicle_id, task.task_id)
        found = asked(ctx, straight)
        can_go_straight = isinstance(found, Assignment)
        if can_go_straight:
            ways.append(Way(scored(task.task, found), straight, found))
        else:
            refused[task.task_id].append(Candidate(straight, found))

        # Straight is taken as it comes, however low the battery; the chargers are looked at
        # for a battery near its threshold or under it, and whenever straight cannot be done.
        as_it_will_be = vehicle.when_free
        near = as_it_will_be.soc_pct <= (
            as_it_will_be.vehicle.charge_threshold_pct + NEAR_THE_THRESHOLD
        )
        if can_go_straight and not near:
            return
        for charger_id in sorted(obs.chargers):
            by_charger = Assign(vehicle.vehicle_id, task.task_id, charger_id)
            found = asked(ctx, by_charger)
            if isinstance(found, Assignment):
                ways.append(Way(scored(task.task, found), by_charger, found))
            else:
                refused[task.task_id].append(Candidate(by_charger, found))

    def _chosen_over(self, best: Way, rest: Sequence[Way]) -> list[Candidate]:
        """What the choice was made over, best first.

        Every other way the task could have been done, by another vehicle or by
        another charger; and what else came close: the next best of the whole
        window, and the best other task for the vehicle that took this one.
        """
        task_id, vehicle_id = best.plan.task_id, best.plan.vehicle_id
        chosen_over = [way for way in rest if way.plan.task_id == task_id]
        near = rest[0] if rest else None
        other_task = next(
            (way for way in rest if way.plan.vehicle_id == vehicle_id and way.score[4] != task_id),
            None,
        )
        for way in (near, other_task):
            # The next best of the window is often a way of this task too: said once.
            if way is not None and not any(earlier is way for earlier in chosen_over):
                chosen_over.append(way)
        chosen_over.sort(key=lambda way: way.score)
        return [Candidate(way.ask, way.plan, way.score[0]) for way in chosen_over]

    def _why(self, best: Way, tasks: int, feasible: int) -> str:
        plan = best.plan
        how = f"by way of charger {plan.charger_id}" if plan.charge is not None else "straight"
        when = (
            "on time" if plan.on_time else f"late by {round(plan.tardiness_min, SAID_AT)} minutes"
        )
        return (
            f"{plan.vehicle_id} takes {plan.task_id} {how}: score {round(best.score[0], SAID_AT)},"
            f" the lowest of the {feasible} ways that can be done over the {tasks} tasks"
            " within twenty minutes; it finishes at"
            f" {Minutes(round(plan.finish_min, SAID_AT))} minutes, {when}"
        )
