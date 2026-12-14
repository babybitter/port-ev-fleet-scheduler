"""Kernel verification of the four disturbance classes, quality faults, and committed locks."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from portev.contracts import parse_event
from portev.domain import Minutes
from portev.sim import (
    Activity,
    ChargerStatus,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FleetWorld,
    ObservationInput,
    QualityStatus,
    SimEngine,
    SimScenario,
    TaskStatus,
)
from portev.sim.errors import BrokenState, SimError
from portev.sim.fleet import CHARGER_STALE
from tests.support.fleet_run import GivesToTheFirst, Scripted, load
from tests.support.toy_run import SEED
from tests.support.yard import a_task, a_vehicle, yard


def _observation_from_case(case: Any, *, source: str = "quality_case") -> ObservationInput:
    field = case.field_name or (
        "task_id"
        if case.fault_type.value == "duplicate_task"
        else ("status_timestamp_min" if case.entity_type == "charger" else "initial_soc_pct")
    )
    value: Any = case.injected_value
    if case.fault_type.value == "missing_soc":
        value = None
    elif case.fault_type.value == "stale_charger_status" and case.injected_value is not None:
        # CSV stores a simulated status timestamp lag relative to shift start/current min.
        value = float(case.injected_value)
    return ObservationInput(
        source=source,
        event_id=case.case_id,
        entity_type=case.entity_type,
        entity_id=case.entity_id,
        field=field,
        value=value,
        observed_at_min=10.0,
        sequence=1,
        fault_type=case.fault_type.value,
        case_id=case.case_id,
        injected_value=case.injected_value,
    )


def test_all_120_dataset_disturbances_execute_as_expected(
    fleet_scenarios: list[SimScenario],
) -> None:
    """Every single one of the 120 dataset disturbances runs cleanly on its scenario."""
    counts = {kind.value: 0 for kind in DisturbanceType}
    for scenario in fleet_scenarios:
        for disturbance in scenario.disturbances:
            world = FleetWorld(scenario)
            engine = SimEngine.load(
                scenario,
                world,
                GivesToTheFirst(),
                run_id=f"DIST-{disturbance.event_id}",
                seed=SEED,
            )
            # Step past initial start so disturbances with start_min > 0 can be injected cleanly.
            first = engine.step_to()
            assert engine.now == 0.0
            injected_events = list(engine.inject(disturbance))
            assert [e.type for e in injected_events] == ["disturbance.injected"]

            all_events = list(first.events) + injected_events
            saw_surge_gt_one = False
            applied_seen = False
            expired_seen = False
            while not engine.outcome:
                step = engine.step_to()
                all_events.extend(step.events)
                applied_seen = applied_seen or any(
                    e.type == "disturbance.applied" for e in step.events
                )
                expired_seen = expired_seen or any(
                    e.type == "disturbance.expired" for e in step.events
                )
                if disturbance.event_type is DisturbanceType.TRAVEL_TIME_SURGE:
                    if applied_seen and not expired_seen:
                        assert world.travel_multiplier() == pytest.approx(disturbance.magnitude)
                        saw_surge_gt_one = True
                    elif expired_seen:
                        assert world.travel_multiplier() == 1.0

            event_types = [e.type for e in all_events]
            assert "disturbance.applied" in event_types
            assert "disturbance.expired" in event_types
            if disturbance.event_type is DisturbanceType.CHARGER_OUTAGE:
                assert any(
                    e.type == "charger.outage" and e.entity == disturbance.target_id
                    for e in all_events
                )
            elif disturbance.event_type is DisturbanceType.TRAVEL_TIME_SURGE:
                assert saw_surge_gt_one
                assert world.travel_multiplier() == 1.0
            elif disturbance.event_type is DisturbanceType.URGENT_TASK_SURGE:
                urgent = [tid for tid in world.tasks if tid.startswith(f"{disturbance.event_id}-T")]
                assert len(urgent) == round(disturbance.magnitude)
                released_ids = {e.entity for e in all_events if e.type == "task.released"}
                assert set(urgent) <= released_ids
            elif disturbance.event_type is DisturbanceType.VEHICLE_DELAY:
                assert any(
                    e.type == "vehicle.delayed" and e.entity == disturbance.target_id
                    for e in all_events
                )
                assert world.vehicles[disturbance.target_id].delayed_until_min is None
            for event in all_events:
                parse_event(event.to_json())
            for vehicle in world.vehicles.values():
                assert vehicle.stands.soc_kwh >= vehicle.vehicle.reserve_kwh - 1e-9
            counts[disturbance.event_type.value] += 1

    assert counts == {
        "charger_outage": 30,
        "travel_time_surge": 30,
        "urgent_task_surge": 30,
        "vehicle_delay": 30,
    }


def test_all_480_dataset_data_quality_cases_produce_expected_outcomes(
    fleet_scenarios: list[SimScenario],
) -> None:
    """All 480 data quality cases hit their expected quarantine, stale, or dedup path."""
    counts = {
        "missing_soc": 0,
        "soc_outlier": 0,
        "stale_charger_status": 0,
        "duplicate_task": 0,
    }
    for scenario in fleet_scenarios:
        for qcase in scenario.quality_cases:
            world = FleetWorld(scenario)
            engine = SimEngine.load(
                scenario,
                world,
                GivesToTheFirst(),
                run_id=f"QUAL-{qcase.case_id}",
                seed=SEED,
            )
            engine.step_to()
            initial_tasks = len(world.tasks)
            obs = _observation_from_case(qcase)
            before_soc = (
                world.vehicles[qcase.entity_id].soc_pct if qcase.entity_type == "vehicle" else None
            )

            events, receipt = engine.observe(obs)
            for event in events:
                parse_event(event.to_json())

            ftype = qcase.fault_type.value
            counts[ftype] += 1
            if ftype in ("missing_soc", "soc_outlier"):
                assert receipt.outcome == "quarantined"
                assert [e.type for e in events[-2:]] == ["soc.invalid", "quality.quarantined"]
                vehicle = world.vehicles[qcase.entity_id]
                assert vehicle.soc_pct == before_soc and vehicle.soc_pct > 0.0
                expected_quality = (
                    QualityStatus.MISSING_SOC
                    if ftype == "missing_soc"
                    else QualityStatus.SOC_OUTLIER
                )
                assert vehicle.quality is expected_quality
                assert vehicle.activity is Activity.QUARANTINED
                # Quarantined vehicle receives zero new task assignments on subsequent steps.
                step = engine.step_to(stop_at_decision_point=True)
                assert vehicle.activity is Activity.QUARANTINED
                assert not any(
                    a.vehicle_id == vehicle.vehicle_id and a.kind == "assign"
                    for d in step.decisions
                    for a in [d.action]
                )
            elif ftype == "stale_charger_status":
                assert receipt.outcome == "stale"
                assert [e.type for e in events] == ["charger.stale", "quality.stale"]
                charger = world.chargers[qcase.entity_id]
                assert charger.is_stale
                assert charger.status is ChargerStatus.STALE
                step = engine.step_to(stop_at_decision_point=True)
                assert not any(
                    a.charger_id == charger.charger_id for d in step.decisions for a in [d.action]
                )
            elif ftype == "duplicate_task":
                assert receipt.outcome == "duplicate"
                assert [e.type for e in events] == ["quality.deduplicated"]
                assert len(world.tasks) == initial_tasks

    assert counts == {
        "missing_soc": 120,
        "soc_outlier": 120,
        "stale_charger_status": 120,
        "duplicate_task": 120,
    }


def test_observation_recovery_staleness_validation_and_quarantine_transitions() -> None:
    """Valid telemetry recovers entities while stale/invalid inputs are dropped or refused."""
    scenario = yard(
        (a_task("T0", "N0", "N3"), a_task("T1", "N0", "N3")),
        vehicles=(a_vehicle("V0", "N0", 60.0),),
    )
    engine = load(scenario, Scripted({1: ()}))
    world = engine.world
    assert isinstance(world, FleetWorld)
    engine.step_to()

    # Blank identifiers or negative clocks/sequence fail.
    for bad in (
        ObservationInput("", "E1", "vehicle", "V0", "soc_pct", 55.0),
        ObservationInput("tel", "E2", "vehicle", "V0", "soc_pct", 55.0, observed_at_min=-1.0),
        ObservationInput("tel", "E3", "vehicle", "V0", "soc_pct", 55.0, sequence=-1),
        ObservationInput("tel", "E4", "crane", "X1", "soc_pct", 55.0),
        ObservationInput("tel", "E5", "vehicle", "NOPE", "soc_pct", 55.0),
        ObservationInput("tel", "E6", "charger", "NOPE", "status", "available"),
        ObservationInput("tel", "E7", "task", "NOPE", "task_id", "NOPE"),
    ):
        with pytest.raises(SimError):
            engine.observe(bad)

    # Outlier jump (>= 20%) quarantines; valid telemetry restores VALID/IDLE; older drops.
    ev_bad, rec_bad = engine.observe(
        ObservationInput("tel", "E-OUT", "vehicle", "V0", "soc_pct", 15.0, 5.0, 2)
    )
    assert rec_bad.outcome == "quarantined" and len(ev_bad) == 2

    ev_ok, rec_ok = engine.observe(
        ObservationInput("tel", "E-GOOD", "vehicle", "V0", "soc_pct", 55.0, 6.0, 3)
    )
    assert rec_ok.outcome == "applied"
    assert [e.type for e in ev_ok] == ["vehicle.idle"]
    assert world.vehicles["V0"].soc_pct == pytest.approx(55.0)
    assert world.vehicles["V0"].activity is Activity.IDLE
    assert world.vehicles["V0"].quality is QualityStatus.VALID

    # Out-of-order telemetry (sequence <= 3 or timestamp < 6.0) drops as stale without changing SoC.
    ev_stale, rec_stale = engine.observe(
        ObservationInput("tel", "E-OLD", "vehicle", "V0", "soc_pct", 52.0, 5.5, 4)
    )
    assert rec_stale.outcome == "stale" and ev_stale == ()
    assert world.vehicles["V0"].soc_pct == pytest.approx(55.0)

    # Non-finite string value quarantines cleanly too; charger stale + recovery restores charger.
    _, rec_nan = engine.observe(
        ObservationInput("tel", "E-NAN", "vehicle", "V0", "soc_pct", "not-a-number", 7.0, 5)
    )
    assert rec_nan.outcome == "quarantined"
    _, rec_ch_stale = engine.observe(
        ObservationInput("tel", "C-STALE", "charger", "C2", "status", "stale", 8.0, 1)
    )
    assert rec_ch_stale.outcome == "stale"
    assert world.chargers["C2"].following(CHARGER_STALE) is ChargerStatus.STALE
    ev_restored, rec_ch_ok = engine.observe(
        ObservationInput("tel", "C-OK", "charger", "C2", "status", "available", 9.0, 2)
    )
    assert rec_ch_ok.outcome == "applied"
    assert [e.type for e in ev_restored] == ["charger.restored"]
    assert world.chargers["C2"].status is ChargerStatus.AVAILABLE


def test_snapshot_resume_locks_committed_actions_across_disturbances_and_faults() -> None:
    """Snapshot resume keeps started work locked while replanning around new faults."""
    tasks = (
        a_task("T0", "N0", "N3", release_min=0.0),
        a_task("T1", "N1", "N3", release_min=20.0),
    )
    vehicles = (a_vehicle("V0", "N0", 70.0), a_vehicle("V1", "N1", 70.0))
    scenario = yard(tasks, vehicles=vehicles)
    engine = load(scenario, GivesToTheFirst())
    world = engine.world
    assert isinstance(world, FleetWorld)

    # Advance until T0 is STARTED (in handling/moving_loaded) so it becomes committed work.
    saw_started = False
    while not engine.outcome:
        engine.step_to(Minutes(11.0))
        if world.tasks["T0"].status is TaskStatus.STARTED:
            saw_started = True
            break
    assert saw_started
    assert "T0" in world.locked_task_ids()
    saved = deepcopy(engine.export_state())

    # Restore into a fresh engine from snapshot and inject faults targeting V0, V1, and C2.
    resumed_world = FleetWorld(scenario)
    resumed = SimEngine.resume(scenario, resumed_world, GivesToTheFirst(), saved)
    assert "T0" in resumed_world.locked_task_ids()

    # T0 is already STARTED on V0: delaying V0 lets T0 finish, then locks V0 out of new tasks.
    resumed.inject(
        Disturbance(
            "D-DELAY-V0",
            DisturbanceType.VEHICLE_DELAY,
            Minutes(resumed.now + 0.1),
            Minutes(60.0),
            "V0",
            1.0,
            DisturbanceUnit.VEHICLE_UNAVAILABLE,
        )
    )
    _, rec = resumed.observe(
        ObservationInput(
            source="quality_case",
            event_id="Q-V1-SOC",
            entity_type="vehicle",
            entity_id="V1",
            field="initial_soc_pct",
            value=None,
            observed_at_min=resumed.now,
            sequence=1,
            fault_type="missing_soc",
            case_id="Q-V1-SOC",
        )
    )
    assert rec.outcome == "quarantined"

    events = []
    while not resumed.outcome:
        events.extend(resumed.step_to().events)

    assert resumed_world.tasks["T0"].status is TaskStatus.COMPLETED
    # V0 finished committed T0 before honoring delay; V1 stayed quarantined and took nothing.
    assert resumed_world.vehicles["V1"].activity is Activity.QUARANTINED
    assert not any(
        e.type == "task.assigned" and e.payload.get("vehicle_id") == "V1" for e in events
    )
    assert any(e.type == "disturbance.applied" and e.entity == "D-DELAY-V0" for e in events)
    assert any(e.type == "vehicle.delayed" and e.entity == "V0" for e in events)


def test_disturbance_state_validation_rejects_corrupt_disturbance_payloads() -> None:
    """State restoration rejects corrupt disturbances, dynamic tasks, and provenance entries."""
    scenario = yard((a_task("T0", "N0", "N3"),), vehicles=(a_vehicle("V0", "N0", 60.0),))
    engine = load(scenario, GivesToTheFirst())
    engine.step_to()
    engine.inject(
        Disturbance(
            "D-SURGE",
            DisturbanceType.TRAVEL_TIME_SURGE,
            Minutes(0.5),
            Minutes(5.0),
            "all_edges",
            1.25,
            DisturbanceUnit.TRAVEL_TIME_MULTIPLIER,
        )
    )
    engine.observe(ObservationInput("tel", "E-1", "vehicle", "V0", "soc_pct", 58.0, 0.2, 1))
    # Advance past start_min=0.5 so D-SURGE is currently active when state is exported.
    engine.step_to(Minutes(1.0), stop_at_decision_point=False)
    saved = engine.export_state()

    bad_unit = deepcopy(saved)
    bad_unit["world"]["disturbances"][0]["unit"] = "charger_count"  # type: ignore[index]
    with pytest.raises(BrokenState):
        SimEngine.resume(scenario, FleetWorld(scenario), GivesToTheFirst(), bad_unit)

    bad_active = deepcopy(saved)
    bad_active["world"]["active_disturbances"].append("MISSING")  # type: ignore[attr-defined]
    with pytest.raises(BrokenState):
        SimEngine.resume(scenario, FleetWorld(scenario), GivesToTheFirst(), bad_active)

    bad_prov = deepcopy(saved)
    bad_prov["world"]["provenance"]["V0/soc_pct"]["sequence"] = -5  # type: ignore[index]
    with pytest.raises(BrokenState):
        SimEngine.resume(scenario, FleetWorld(scenario), GivesToTheFirst(), bad_prov)

    bad_task_flags = deepcopy(saved)
    bad_task_flags["world"]["dynamic_tasks"].append(  # type: ignore[attr-defined]
        {
            "task_id": "DYN-1",
            "release_min": 1.0,
            "deadline_min": 50.0,
            "priority": 1,
            "origin_node": "N0",
            "destination_node": "N3",
            "load_class": "standard",
            "loaded_distance_km": 1.0,
            "loaded_travel_min": 3.0,
            "handling_min": 5.0,
            "loaded_kwh_per_km": 4.0,
            "handling_energy_kwh": 2.0,
        }
    )
    with pytest.raises(BrokenState):
        SimEngine.resume(scenario, FleetWorld(scenario), GivesToTheFirst(), bad_task_flags)
