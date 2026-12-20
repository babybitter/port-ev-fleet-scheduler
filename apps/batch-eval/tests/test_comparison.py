"""Replay the 28 + 120 + 5 competition inputs as individual cases."""

from collections import Counter

import pytest

from portev.batch_eval.comparison import compare


def test_branch_has_multiple_identical_decisions_before_application():
    result = compare("S006", 42, 1, 130, 5, "branch", 3)
    left, right = result["left"], result["right"]
    boundary = next(e["seq"] for e in left["events"] if e["k"] == "disturbance.applied")
    for field in ("events", "decisions"):
        key = "seq" if field == "events" else "event_seq"
        prefix = [e for e in left[field] if e[key] < boundary]
        assert prefix == [e for e in right[field] if e[key] < boundary]
        assert len({e["t"] for e in prefix}) > 1
    assert all(
        d["policy"] == ("rolling_heuristic" if d["event_seq"] < boundary else "fcfs_baseline")
        for d in left["decisions"]
    )
    assert {d["policy"] for d in right["decisions"]} == {"rolling_heuristic"}


CASES = (
    [("S006", t, k, 3, 5, "branch") for t in (117, 15, 60, 130, 1, 225, 450) for k in range(4)]
    + [(f"S{i:03d}", 45 + 3 * i, k, i % 3 + 1, 5, "branch") for i in range(1, 31) for k in range(4)]
    + [("S006", 117, k, 2, 12, "dual") for k in range(-1, 4)]
)


@pytest.mark.parametrize(("sid", "at", "kind", "charger", "count", "mode"), CASES)
def test_dynamic_matrix(sid, at, kind, charger, count, mode):
    result = compare(sid, 42, kind, at, count, mode, charger)
    for side in (result["left"], result["right"]):
        events = side["events"]
        assert events[-1]["k"] == "run.finished"
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        types = Counter(e["k"] for e in events)
        assert types["disturbance.applied"] == int(kind >= 0)
        started = set()
        done = set()
        for e in events:
            task = e["id"]
            if e["k"] == "task.started":
                assert task not in started
                started.add(task)
            if e["k"] == "task.completed":
                assert task in started and task not in done
                assert e["p"]["with_travel_kwh"] >= e["p"]["energy_kwh"] - 1e-6
                done.add(task)
            if e["k"] == "task.assigned":
                assert task not in started
            if (
                kind == 0
                and e["k"] == "charge.started"
                and at <= e["t"] < result["event"]["end_min"]
            ):
                assert e["p"]["charger_id"] != result["event"]["target_id"]
        if kind >= 0:
            assert side["replans"][0]["t"] == at
        if kind == 0 and result["event"]["end_min"] <= 480:
            assert types["charger.restored"] == 1
        for audit in side["replans"]:
            assert events[audit["seq"] - 1]["k"] == audit["phase"]
            assert not set(audit["retained"]) & set(audit["released"])
            assert set(audit["direct"]) <= set(audit["released"])
            assert set(audit["locked"]) <= set(audit["retained"])
            for seq in audit["cancellations"]:
                assert events[seq - 1]["k"] == "charge.cancelled"
            for seq in audit["assignments"]:
                e = events[seq - 1]
                assert e["k"] == "task.assigned" and seq > audit["seq"]
                assert e["id"] in audit["released"] + audit["introduced"]


@pytest.mark.parametrize("seed", [0, 42])
def test_no_event_uses_unmodified_engine_and_full_energy(seed):
    from portev.batch_eval.comparison import scenarios
    from portev.dispatch import make
    from portev.eval.summary import evaluate
    from portev.sim import FleetWorld, SimEngine, load_scenario

    result = compare("S006", seed=seed, kind=-1)
    assert result["window_min"] is None and result["rule"] == "standard"
    scenario = load_scenario({**scenarios()["S006"], "seed": seed})
    for side, name in [("left", "fcfs_baseline"), ("right", "rolling_heuristic")]:
        engine = SimEngine.load(
            scenario, FleetWorld(scenario), make(name), run_id="comparison", seed=seed, config=None
        )
        events = engine.step_to(stop_at_decision_point=False).events
        reference = evaluate(scenario, events, run_id="comparison", policy=name, seed=seed)
        assert reference.summary.to_json() == result[side]["summary"]
        assert {r.task_id: r.energy_kwh for r in reference.tasks if r.is_done} == {
            e["id"]: e["p"]["with_travel_kwh"]
            for e in result[side]["events"]
            if e["k"] == "task.completed"
        }


def test_outage_is_a_surprise_and_an_early_repair_allows_later_charging():
    early = compare(mode="branch", kind=0, at=15)
    assert any(
        e["k"] == "charge.started"
        and e["p"]["charger_id"] == "S006-C03"
        and e["t"] >= early["event"]["end_min"]
        for e in early["right"]["events"]
    )
    later = compare(mode="branch", kind=0, at=130)
    urgent = compare(mode="branch", kind=1, at=130)
    assert later["left"]["replans"][0]["locked"]
    assert later["left"]["replans"][0]["reopened"]

    def prefix(result):
        side = result["left"]
        return [d for d in side["decisions"] if d["event_seq"] < side["replans"][0]["seq"]]

    assert prefix(later) == prefix(urgent)


def test_replan_audit_does_not_claim_unrelated_work_at_the_same_time():
    from portev.batch_eval.comparison import link_replans
    from portev.domain import Minutes
    from portev.sim import Event

    events = [
        Event(i, Minutes(17), kind, entity, {"vehicle_id": "V"})
        for i, (kind, entity) in enumerate(
            [
                ("disturbance.applied", "E1"),
                ("charge.cancelled", "V"),
                ("task.released", "T1"),
                ("disturbance.applied", "E2"),
                ("task.released", "T2"),
                ("task.assigned", "T3"),
                ("task.assigned", "T2"),
                ("task.assigned", "T1"),
            ],
            1,
        )
    ]
    audits = [
        {
            "event_id": "E" + k,
            "phase": "disturbance.applied",
            "released": ["T" + k],
            "introduced": [],
            "assignments": [],
            "cancellations": [],
        }
        for k in ("1", "2")
    ]
    link_replans(events, audits)
    assert audits[0]["assignments"] == [8] and audits[0]["cancellations"] == [2]
    assert audits[1]["assignments"] == [7] and audits[1]["cancellations"] == []
