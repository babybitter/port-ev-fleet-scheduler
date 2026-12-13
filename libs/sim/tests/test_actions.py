"""The values the kernel hands between a policy and the world, and what a policy
is shown.

They are plain values. An action and what would come of it are written the way
the worker sends them on, and the names of the statuses are those of the tables
of the database where there are such tables: one rule has one name.
"""

from __future__ import annotations

import json

import pytest

from portev.domain import Kilometres, KilowattHours, Minutes, Percent, VehicleState
from portev.persistence.runtime import QUALITY_STATUSES, TASK_STATUSES
from portev.sim import (
    Activity,
    Assign,
    Assignment,
    Candidate,
    ChargePlan,
    ChargerStatus,
    ChargerView,
    GiveUp,
    Moment,
    Observation,
    QualityStatus,
    Refused,
    SimScenario,
    TaskStatus,
    TaskView,
    VehicleView,
)

# --- what a policy asks for, and what is kept of it -------------------------------------------


def test_an_action_says_its_kind_and_is_written_as_the_worker_sends_it_on() -> None:
    assign = Assign("V0", "T0", "TOY-C01", KilowattHours(60.0), "the battery is low")

    assert assign.kind == "assign"
    assert assign.to_json() == {
        "kind": "assign",
        "vehicle_id": "V0",
        "task_id": "T0",
        "charger_id": "TOY-C01",
        "charge_to_kwh": 60.0,
        "rationale": "the battery is low",
    }
    assert Assign("V0", "T0").to_json() == {
        "kind": "assign",
        "vehicle_id": "V0",
        "task_id": "T0",
        "charger_id": None,
        "charge_to_kwh": None,
        "rationale": "",
    }


def test_a_task_is_left_by_name_and_with_the_reason() -> None:
    give_up = GiveUp("T0", "no_feasible_vehicle", "nothing was left")

    assert give_up.kind == "give_up"
    assert (give_up.task_id, give_up.vehicle_id, give_up.charger_id) == ("T0", None, None)
    assert give_up.to_json() == {
        "kind": "give_up",
        "task_id": "T0",
        "reason": "no_feasible_vehicle",
        "rationale": "nothing was left",
    }
    bare = GiveUp("T0", "none")
    assert bare.rationale == "" and bare.to_json()["rationale"] == ""


def test_what_cannot_be_done_and_what_was_looked_at_are_written_as_json() -> None:
    looked = Assign("V0", "T0")

    assert Refused("no such task").to_json() == {"refused": "no such task"}
    assert Candidate(looked, None, 0.5).to_json() == {
        "action": looked.to_json(),
        "outcome": None,
        "score": 0.5,
    }
    assert Candidate(looked, Refused("no such task")).to_json() == {
        "action": looked.to_json(),
        "outcome": {"refused": "no such task"},
        "score": None,
    }


# --- what would come of an assignment --------------------------------------------------------


def a_charge() -> ChargePlan:
    return ChargePlan(
        "TOY-C01",
        Minutes(5.0),
        Minutes(7.0),
        Minutes(37.0),
        Minutes(2.0),
        KilowattHours(30.0),
        Percent(20.0),
        Percent(50.0),
    )


def an_assignment(charge: ChargePlan | None = None) -> Assignment:
    return Assignment(
        "V0",
        "T0",
        charge,
        Minutes(0.0),
        Minutes(8.0),
        Minutes(18.0),
        Percent(20.0),
        Percent(45.0),
        KilowattHours(25.0),
        Kilometres(1.5),
        True,
        Minutes(0.0),
    )


def test_an_assignment_is_written_as_a_row_of_the_task_results_before_it_is_rounded() -> None:
    written = an_assignment(a_charge()).to_json()

    assert written == {
        "vehicle_id": "V0",
        "task_id": "T0",
        "charge": {
            "charger_id": "TOY-C01",
            "arrive_min": 5.0,
            "start_min": 7.0,
            "end_min": 37.0,
            "wait_min": 2.0,
            "energy_kwh": 30.0,
            "soc_before_pct": 20.0,
            "soc_after_pct": 50.0,
        },
        "depart_min": 0.0,
        "start_min": 8.0,
        "finish_min": 18.0,
        "soc_before_pct": 20.0,
        "soc_after_pct": 45.0,
        "energy_kwh": 25.0,
        "empty_distance_km": 1.5,
        "on_time": True,
        "tardiness_min": 0.0,
    }
    assert json.loads(json.dumps(written)) == written


def test_an_assignment_tells_of_its_charger_and_its_wait_only_when_it_charged() -> None:
    with_charge = an_assignment(a_charge())
    assert with_charge.charger_id == "TOY-C01" and with_charge.charge_wait_min == 2.0

    plain = an_assignment()
    assert plain.charger_id is None and plain.charge_wait_min == 0.0
    assert plain.to_json()["charge"] is None


# --- what a policy is shown ------------------------------------------------------------------


def test_a_view_tells_of_the_record_it_is_of_and_of_where_it_stands(toy: SimScenario) -> None:
    vehicle = VehicleView(
        VehicleState(toy.vehicles["V0"], "N1", Percent(60.0), Minutes(12.0)),
        Activity.MOVING_EMPTY,
        "T0",
        "N0",
        Percent(61.0),
        QualityStatus.VALID,
    )
    assert vehicle.vehicle_id == "V0" and vehicle.free_from_min == 12.0
    assert vehicle.when_free.node_id == "N1"

    charger = ChargerView(toy.chargers["TOY-C01"], ChargerStatus.OCCUPIED, Minutes(9.0), (), ())
    assert charger.charger_id == "TOY-C01" and charger.busy_until_min == 9.0

    task = TaskView(toy.tasks["T0"], TaskStatus.ASSIGNED, "V0", Minutes(8.0), Minutes(18.0))
    assert task.task_id == "T0" and task.is_released


@pytest.mark.parametrize("status", list(TaskStatus))
def test_a_task_is_released_from_the_minute_it_is_released_until_it_is_cancelled(
    toy: SimScenario, status: TaskStatus
) -> None:
    view = TaskView(toy.tasks["T0"], status, None, None, None)

    assert view.is_released == (status not in (TaskStatus.PENDING, TaskStatus.CANCELLED))


def test_an_observation_tells_of_the_minute_it_was_taken_at(toy: SimScenario) -> None:
    moment = Moment(Minutes(12.5), 3, "task.released")
    shown = Observation(moment, "TOY", toy.shift, {}, {}, {}, (), ())

    assert shown.now == 12.5 and shown.moment is moment
    assert shown.shift == toy.shift and shown.disturbances == ()


# --- the names of things ---------------------------------------------------------------------


def test_the_names_of_the_statuses_are_those_of_the_tables_of_the_database() -> None:
    """A status the kernel says of a task or of a record is the status the projection keeps."""
    assert [status.value for status in TaskStatus] == list(TASK_STATUSES)
    assert [status.value for status in QualityStatus] == list(QUALITY_STATUSES)
