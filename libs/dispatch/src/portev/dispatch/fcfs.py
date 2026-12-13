"""The fixed baseline of the data set: first come, first served, earliest finish.

It is the anchor every other policy is compared with, and it reproduces the
reference results of the data set row for row. Its rules were read off those
1,200 rows (decision 0018):

- The plan is fixed at the first decision point, from the scenario as it is
  given. Every task is given then, one at a time, the one released first
  before the others; of those released at the same minute, the one with the
  higher priority, then the one with the lower number. So a vehicle sets out
  before its task is released when that brings it to the origin on time.
- For a vehicle, the way straight to the task is a candidate when it can be
  done and the battery, as the vehicle will be when it is free, is above its
  charge threshold. Otherwise the candidates are the ways by each charger.
- Of all the candidates the one with the earliest finish is taken; a tie goes
  to the shorter wait at the charger, then to the lower vehicle number, then
  to the lower charger number. Finish and wait are rounded to three decimals
  before they are compared, as they are in the reference results.
- A task no vehicle can do is left without one.

A task given back later, as a charger outage gives back what it touches, is
given again at the decision point that follows, against the run as it stands
then.

The kernel works each way out (``portev.sim.plans``); the policy only chooses.
What it looked at and did not take goes with the choice to the kernel, so that
the choice can be explained later by what it was chosen over.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from portev.dispatch.registry import register
from portev.domain import Minutes
from portev.sim import (
    Action,
    Assign,
    Assignment,
    Candidate,
    DecisionContext,
    GiveUp,
    Observation,
    Outcome,
    SimError,
    VehicleView,
)
from portev.sim.fleet import WAITING
from portev.sim.observation import TaskView

RANKED_AT = 3
"""The decimals a finish and a wait are rounded to before candidates are ranked."""

Rank = tuple[float, float, str, str]
"""What candidates are ranked by: finish, wait at the charger, vehicle, charger."""


def first_come_first_served(tasks: Iterable[TaskView]) -> list[TaskView]:
    """The tasks that can be given, the one to be given first at the head."""
    return sorted(
        (view for view in tasks if view.status in WAITING),
        key=lambda view: (view.task.release_min, -view.task.priority, view.task_id),
    )


def ranked(plan: Assignment) -> Rank:
    return (
        round(plan.finish_min, RANKED_AT),
        round(plan.charge_wait_min, RANKED_AT),
        plan.vehicle_id,
        plan.charger_id or "",
    )


def asked(ctx: DecisionContext, action: Assign) -> Outcome:
    """What the world answers of an assignment: the plan, or why there is none.

    The kernel answers nothing only to an action that asks for no plan, and an
    assignment asks for one. A world that says otherwise is not guessed at.
    """
    found = ctx.preview(action)
    if found is None:
        raise SimError(
            f"nothing is said of giving task {action.task_id} to vehicle {action.vehicle_id},"
            " and an assignment is answered with a plan or a refusal"
        )
    return found


@register("fcfs_baseline")
class FcfsBaseline:
    """The fixed baseline, as a policy of the kernel.

    It asks for one task at a time and is asked again at the same decision
    point until nothing is left waiting, so that every task is given against
    the run as it stands after the tasks before it.
    """

    name = "fcfs_baseline"
    version = "1.0.0"

    def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Action]:
        waiting = first_come_first_served(obs.tasks.values())
        if not waiting:
            return ()
        task = waiting[0]

        ways: list[tuple[Rank, Assign, Assignment]] = []
        looked_at: list[Candidate] = []
        for vehicle_id in sorted(obs.vehicles):
            self._ways_of(obs, obs.vehicles[vehicle_id], task, ctx, ways, looked_at)

        if not ways:
            ctx.consider(*looked_at)
            return (
                GiveUp(
                    task.task_id,
                    "no_feasible_vehicle",
                    f"no vehicle can do {task.task_id}:"
                    f" {len(looked_at)} ways looked at, and none can",
                ),
            )

        best = min(ways, key=lambda way: way[0])
        # What it was chosen over: the other ways that could have done it, best first, and
        # those that could not.
        ctx.consider(
            *(Candidate(one[1], one[2], one[0][0]) for one in ways if one is not best),
            *looked_at,
        )
        return (replace(best[1], rationale=self._why(best[2], len(ways))),)

    def _ways_of(
        self,
        obs: Observation,
        vehicle: VehicleView,
        task: TaskView,
        ctx: DecisionContext,
        ways: list[tuple[Rank, Assign, Assignment]],
        looked_at: list[Candidate],
    ) -> None:
        """Look up what it would take `vehicle` to do `task`, and file what comes of it."""
        straight = Assign(vehicle.vehicle_id, task.task_id)
        found = asked(ctx, straight)
        if isinstance(found, Assignment):
            # Straight only when the battery will be above its threshold; at or under it,
            # the vehicle charges first, however well going straight would have done.
            if vehicle.when_free.soc_pct > vehicle.when_free.vehicle.charge_threshold_pct:
                ways.append((ranked(found), straight, found))
                return
            looked_at.append(Candidate(straight, found, ranked(found)[0]))
        else:
            looked_at.append(Candidate(straight, found))
        for charger_id in sorted(obs.chargers):
            by_charger = Assign(vehicle.vehicle_id, task.task_id, charger_id)
            found = asked(ctx, by_charger)
            if isinstance(found, Assignment):
                ways.append((ranked(found), by_charger, found))
            else:
                looked_at.append(Candidate(by_charger, found))

    def _why(self, plan: Assignment, how_many: int) -> str:
        how = f"by way of charger {plan.charger_id}" if plan.charge is not None else "straight"
        return (
            f"{plan.vehicle_id} has the earliest finish of the {how_many} ways that can do"
            f" {plan.task_id}: {Minutes(round(plan.finish_min, RANKED_AT))} minutes, {how}"
        )
