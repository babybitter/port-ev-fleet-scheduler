"""Automated tests for full-target KPI acceptance runner and report generator."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

import portev.batch_eval as batch_eval_pkg
import portev.batch_eval.acceptance as acc_mod
from portev.batch_eval.acceptance import (
    TargetVerdict,
    _EventTimedDispatcher,
    _pooled_summary,
    _summarize_disturbance_rows,
    _worst_and_percentiles,
    evaluate_480_quality_cases,
    evaluate_acceptance_targets,
    main,
    run_full_kpi_acceptance,
)
from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.batch_eval.report import TrialOutcome
from portev.batch_eval.runner import PolicySpec, parse_policy_spec
from portev.persistence.pack import PackTable, read_pack
from portev.sim import FleetWorld, SimEngine, load_scenario
from tests.support.fleet_run import GivesToTheFirst
from tests.support.yard import a_task, yard

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / "docs" / "数据集"


def _sliced_pack(tmp_path: Path, scenario_ids: tuple[str, ...] = ("S001", "S006")) -> Path:
    """Build a tiny valid DataPack slice in tmp_path covering normal + stress scenarios."""
    full = read_pack(DATASET)
    keep = set(scenario_ids)
    out = tmp_path / "pack"
    out.mkdir()
    files: dict[str, PackTable] = {}
    for name, table in full.files.items():
        rows = [row for row in table.cells if row.get("scenario_id") in keep]
        files[name] = replace(table, cells=rows, rows=list(rows))
    sliced = replace(full, directory=out, files=files)
    manifest = json.loads(json.dumps(full.manifest))
    manifest["row_counts_excluding_headers"] = {name: len(tbl.cells) for name, tbl in files.items()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for name, tbl in files.items():
        import csv

        with (out / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(tbl.columns))
            writer.writeheader()
            writer.writerows(tbl.cells)
    assert sliced.scenario_ids == list(scenario_ids)
    return out


def _sample_trial(
    sid: str,
    regime: str,
    policy: str,
    *,
    seed: int = 20261210,
    on_time_rate: float = 90.0,
    tardiness: float = 2.0,
    p90_tardiness: float = 5.0,
    wait_min: float = 2.0,
    sessions: int = 3,
    energy: float = 12.2,
    violations: int = 0,
    completed: int = 40,
) -> TrialOutcome:
    return TrialOutcome(
        scenario_id=sid,
        load_regime=regime,
        policy_id=policy,
        seed=seed,
        summary={
            "task_count": 40,
            "completed_tasks": completed,
            "completion_rate_pct": round(100.0 * completed / 40, 3),
            "on_time_tasks": round(40 * on_time_rate / 100.0),
            "on_time_completion_rate_pct": on_time_rate,
            "mean_tardiness_min": tardiness,
            "p90_tardiness_min": p90_tardiness,
            "charging_sessions": sessions,
            "total_charge_queue_min": round(wait_min * sessions, 3),
            "mean_charge_wait_min_per_session": wait_min,
            "total_energy_used_kwh": round(energy * completed, 3),
            "energy_per_completed_task_kwh": energy,
            "total_charge_delivered_kwh": 120.0,
            "reserve_violations": violations,
            "unassigned_tasks": 40 - completed,
            "energy_cost": 0.0,
            "peak_charge_power_kw": 120.0,
            "vehicle_utilization_pct": 30.0,
            "quality_handling_rate_pct": 100.0,
        },
        latencies_ms=(1.0, 2.0, 3.0),
        wall_ms=15.0,
    )


def test_helpers_pooled_percentiles_dispatcher_and_disturbance_summary() -> None:
    assert batch_eval_pkg.TargetVerdict is TargetVerdict
    with pytest.raises(AttributeError):
        _ = batch_eval_pkg.NON_EXISTENT_EXPORT

    assert _pooled_summary([]) == {}
    assert _worst_and_percentiles([], "on_time_completion_rate_pct", higher_is_better=True) == {}

    zero_out = _sample_trial("S001", "normal", "p", completed=0, sessions=0, wait_min=0.0)
    zero_out.summary["task_count"] = 0
    assert _pooled_summary([zero_out])["completion_rate_pct"] == 0.0

    items = [
        _sample_trial("S001", "normal", "rolling_heuristic", on_time_rate=100.0, tardiness=0.0),
        _sample_trial("S030", "stress", "rolling_heuristic", on_time_rate=65.0, tardiness=10.0),
    ]
    hi = _worst_and_percentiles(items, "on_time_completion_rate_pct", higher_is_better=True)
    lo = _worst_and_percentiles(items, "mean_tardiness_min", higher_is_better=False)
    assert hi["worst_scenario"]["scenario_id"] == "S030"
    assert lo["worst_scenario"]["scenario_id"] == "S030"
    assert (
        _worst_and_percentiles(
            [_sample_trial("S001", "normal", "p", sessions=0)],
            "energy_cost",
            higher_is_better=False,
        )["mean"]
        == 0.0
    )

    assert _summarize_disturbance_rows([])["total_cases"] == 0
    ds = _summarize_disturbance_rows(
        [
            {
                "disturbance_id": "S001-D01",
                "disturbance_type": "charger_outage",
                "policy_id": "rolling_heuristic",
                "lifecycle_ok": True,
                "reserve_violations": 0,
                "completion_rate_pct": 100.0,
                "on_time_completion_rate_pct": 90.0,
                "mean_tardiness_min": 2.0,
                "energy_per_completed_task_kwh": 12.4,
                "latencies_ms": [1.5, 4.5],
            }
        ]
    )
    assert ds["total_cases"] == 1 and ds["overall_replan_latency_ms"]["p95"] == pytest.approx(4.35)

    sc = yard(
        (
            a_task("T0", "N0", "N1", release_min=0.0),
            a_task("T1", "N1", "N2", release_min=10.0),
        )
    )
    timed = _EventTimedDispatcher(GivesToTheFirst())
    eng = SimEngine.load(sc, FleetWorld(sc), timed, run_id="t", seed=1)
    eng.step_to(stop_at_decision_point=True)
    assert len(timed.initial_ms) >= 1 and timed.replan_ms == []
    timed.mark_disturbance()
    eng.step_to(stop_at_decision_point=True)
    assert len(timed.replan_ms) >= 1


def test_evaluate_acceptance_targets_catches_every_failure_mode(tmp_path: Path) -> None:
    good_std = [
        _sample_trial(
            "S001",
            "normal",
            "fcfs_baseline",
            on_time_rate=80.0,
            tardiness=5.6,
            wait_min=10.1,
            energy=14.2,
        ),
        _sample_trial(
            "S006",
            "stress",
            "fcfs_baseline",
            on_time_rate=49.0,
            tardiness=16.2,
            wait_min=12.3,
            energy=13.5,
        ),
        _sample_trial(
            "S001",
            "normal",
            "rolling_heuristic",
            on_time_rate=98.0,
            tardiness=0.2,
            wait_min=0.0,
            energy=12.0,
        ),
        _sample_trial(
            "S006",
            "stress",
            "rolling_heuristic",
            on_time_rate=80.0,
            tardiness=4.9,
            wait_min=1.7,
            energy=12.4,
        ),
    ]
    good_single = {
        "total_cases": 120,
        "reserve_violations": 0,
        "overall_replan_latency_ms": {"p50": 0.1, "p95": 5.0, "max": 12.0, "count": 240},
        "by_policy": {
            "rolling_heuristic": {
                "cases": 120,
                "replan_latency_ms": {"p50": 0.1, "p95": 5.0, "max": 12.0, "count": 120},
            }
        },
    }
    good_compound = {"total_cases": 30, "reserve_violations": 0}
    good_quality = {
        "total": 480,
        "passed": 480,
        "failed": 0,
        "handling_rate_pct": 100.0,
        "by_fault_type": {"missing_soc": {"total": 120, "passed": 120, "failed": 0}},
        "failures": [],
    }
    specs = [parse_policy_spec("fcfs_baseline"), parse_policy_spec("rolling_heuristic")]
    std_report = {
        "groups": {
            "all": {"metrics": {"rolling_heuristic": {"mean_charge_wait_min_per_session": 0.9}}},
            "stress": {"metrics": {}},
        },
        "latency_ms": {"rolling_heuristic": {"p95": 6.0}},
    }

    verdicts = evaluate_acceptance_targets(
        standard_report=std_report,
        standard_outcomes=good_std,
        single_disturbance=good_single,
        compound_disturbance=good_compound,
        quality_report=good_quality,
        policy_specs=specs,
        baseline_policy="fcfs_baseline",
        recommended_policy="rolling_heuristic",
        report_dir=tmp_path,
    )
    by_id = {v.target_id: v for v in verdicts}
    assert all(by_id[f"KPI-0{i}"].passed for i in range(1, 8))
    assert by_id["KPI-08"].status == "PENDING_HUMAN_TRIAL" and not by_id["KPI-08"].passed
    assert by_id["KPI-01"].evidence_path.endswith("standard-30/report.json")
    assert by_id["KPI-06"].evidence_path.endswith("disturbances_120.csv")
    assert by_id["KPI-07"].evidence_path.endswith("data_quality_480.csv")

    bad_std = [
        _sample_trial(
            "S001",
            "normal",
            "fcfs_baseline",
            on_time_rate=80.0,
            tardiness=5.6,
            wait_min=10.1,
            energy=14.2,
        ),
        _sample_trial(
            "S006",
            "stress",
            "fcfs_baseline",
            on_time_rate=49.0,
            tardiness=16.2,
            wait_min=12.3,
            energy=13.5,
        ),
        _sample_trial(
            "S001",
            "normal",
            "rolling_heuristic",
            on_time_rate=70.0,
            tardiness=6.0,
            wait_min=9.5,
            energy=14.5,
            violations=1,
            completed=38,
        ),
        _sample_trial(
            "S006",
            "stress",
            "rolling_heuristic",
            on_time_rate=50.0,
            tardiness=15.0,
            wait_min=9.5,
            energy=14.5,
            violations=1,
            completed=38,
        ),
    ]
    bad_single = {
        **good_single,
        "reserve_violations": 2,
        "by_policy": {
            "rolling_heuristic": {
                "cases": 120,
                "replan_latency_ms": {"p50": 1500.0, "p95": 2500.0, "max": 3000.0, "count": 120},
            }
        },
    }
    bad_compound = {"total_cases": 30, "reserve_violations": 1}
    bad_quality = {**good_quality, "passed": 479, "failed": 1, "handling_rate_pct": 99.792}
    bad_verdicts = {
        v.target_id: v
        for v in evaluate_acceptance_targets(
            standard_report=std_report,
            standard_outcomes=bad_std,
            single_disturbance=bad_single,
            compound_disturbance=bad_compound,
            quality_report=bad_quality,
            policy_specs=specs,
            baseline_policy="fcfs_baseline",
            recommended_policy="rolling_heuristic",
        )
    }
    for idx in range(1, 8):
        assert bad_verdicts[f"KPI-0{idx}"].status == "FAIL", f"KPI-0{idx} should fail"
    assert bad_verdicts["KPI-05"].measured["total_violations"] == 5


def test_quality_cases_audit_and_failure_detection(tmp_path: Path) -> None:
    mini_dir = _sliced_pack(tmp_path, ("S001",))
    pack = read_pack(mini_dir)
    parsed = {sid: load_scenario(p) for sid, p in contracts_from_pack(pack).items()}

    audit = evaluate_480_quality_cases(parsed, pack)
    assert audit["total"] == 16 and audit["passed"] == 16 and audit["failed"] == 0
    assert audit["handling_rate_pct"] == 100.0
    assert set(audit["by_fault_type"]) == {
        "duplicate_task",
        "missing_soc",
        "soc_outlier",
        "stale_charger_status",
    }

    # Missing scenario id is caught and recorded as failure rather than crashing the audit.
    broken = evaluate_480_quality_cases({}, pack)
    assert broken["failed"] == 16 and broken["passed"] == 0


def test_end_to_end_acceptance_runner_and_cli_strict_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 2-scenario sliced pack (S001 normal + S006 stress) exercises every real runner path fast.
    mini_dir = _sliced_pack(tmp_path, ("S001", "S006"))
    out_dir = tmp_path / "acc-out"

    # Full 2-scenario slice has 8 single disturbances & 32 quality cases, so strict mode
    # with default 120/480 dataset gates returns exit code 1 while still writing all artifacts.
    rc_subset_strict = main(
        [
            "--pack",
            str(mini_dir),
            "--out",
            str(out_dir),
            "--policies",
            "fcfs_baseline,rolling_heuristic,rl_policy",
            "--disturbance-policies",
            "rolling_heuristic,rl_policy",
            "--rl-seeds",
            "20261210",
            "--stochastic-repeats",
            "2",
            "--workers",
            "2",
            "--strict",
        ]
    )
    assert rc_subset_strict == 1
    assert (out_dir / "acceptance_report.json").is_file()
    md_text = (out_dir / "acceptance_report.md").read_text(encoding="utf-8")
    assert "第四阶段全目标 KPI 验收报告" in md_text
    assert "主推策略分布与最差场景" in md_text
    assert (out_dir / "standard-30" / "report.json").is_file()
    assert (out_dir / "disturbances_120.csv").is_file()
    assert (out_dir / "disturbances_compound.csv").is_file()
    assert (out_dir / "data_quality_480.csv").is_file()
    loaded = json.loads((out_dir / "acceptance_report.json").read_text(encoding="utf-8"))
    assert len(loaded["verdicts"]) == 8

    # Scaling dataset-size gates to the 2-scenario slice lets --strict return exit code 0.
    monkeypatch.setattr(acc_mod, "TARGET_SINGLE_DISTURBANCE_TOTAL", 8)
    monkeypatch.setattr(acc_mod, "TARGET_QUALITY_TOTAL", 32)
    rc_ok = main(
        [
            "--pack",
            str(mini_dir),
            "--out",
            str(tmp_path / "cli-ok"),
            "--policies",
            "fcfs_baseline,rolling_heuristic",
            "--disturbance-policies",
            "rolling_heuristic",
            "--stochastic-repeats",
            "1",
            "--workers",
            "2",
            "--strict",
        ]
    )
    assert rc_ok == 0

    # Sequential single-worker branch + strict failure exit code 1 when threshold tightens.
    monkeypatch.setattr(acc_mod, "TARGET_ON_TIME_ALL_PCT", 99.9)
    rc_fail = main(
        [
            "--pack",
            str(mini_dir),
            "--out",
            str(tmp_path / "cli-fail"),
            "--policies",
            "fcfs_baseline,rolling_heuristic",
            "--disturbance-policies",
            "rolling_heuristic",
            "--stochastic-repeats",
            "1",
            "--workers",
            "1",
            "--no-compound",
            "--no-quality",
            "--strict",
        ]
    )
    assert rc_fail == 1

    # Direct API call without out_dir (covers out_dir=None path) and without stochastic policies.
    direct = run_full_kpi_acceptance(
        pack_dir=mini_dir,
        out_dir=None,
        policies=("fcfs_baseline", "rolling_heuristic"),
        disturbance_policies=("fcfs_baseline",),
        stochastic_repeat_seeds=1,
        workers=1,
        include_compound=False,
        include_quality=False,
    )
    assert direct["artifacts"] == {}
    assert direct["stochastic_stability"] == {}

    assert parse_policy_spec("rolling_heuristic").policy_name == "rolling_heuristic"
    assert PolicySpec("p", "rolling_heuristic").policy_id == "p"
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    help_run = subprocess.run(
        [sys.executable, "-m", "portev.batch_eval.acceptance", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--strict" in help_run.stdout
