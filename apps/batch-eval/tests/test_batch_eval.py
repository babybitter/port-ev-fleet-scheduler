"""Unit, paired comparison, report export, and 30x3 performance tests for ``portev.batch_eval``."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from portev.batch_eval import (
    TrialOutcome,
    build_fingerprint,
    build_report,
    run_batch_evaluation,
    write_reports,
)
from portev.batch_eval.cli import main
from portev.batch_eval.fingerprint import deps_fingerprint, inputs_fingerprint
from portev.batch_eval.runner import parse_policy_spec, run_single_trial
from portev.dispatch import UnknownPolicy

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / "docs" / "数据集"


def _outcome(
    scenario_id: str,
    regime: str,
    policy_id: str,
    seed: int,
    *,
    on_time_pct: float,
    mean_tard: float,
    p90_tard: float,
    energy_per_task: float,
    reserve_violations: int = 0,
) -> TrialOutcome:
    return TrialOutcome(
        scenario_id=scenario_id,
        load_regime=regime,
        policy_id=policy_id,
        seed=seed,
        summary={
            "completion_rate_pct": 100.0,
            "on_time_completion_rate_pct": on_time_pct,
            "mean_tardiness_min": mean_tard,
            "p90_tardiness_min": p90_tard,
            "mean_charge_wait_min_per_session": 1.0,
            "total_charge_queue_min": 2.0,
            "total_energy_used_kwh": energy_per_task * 40.0,
            "energy_per_completed_task_kwh": energy_per_task,
            "total_charge_delivered_kwh": 100.0,
            "reserve_violations": reserve_violations,
            "unassigned_tasks": 0,
            "energy_cost": 12.0,
            "peak_charge_power_kw": 60.0,
            "vehicle_utilization_pct": 55.0,
            "quality_handling_rate_pct": 100.0,
            "task_count": 40,
            "completed_tasks": 40,
            "on_time_tasks": round(40 * on_time_pct / 100.0),
            "replan_latency_ms": {"p50": 1.0, "p95": 2.0, "max": 3.0},
        },
        latencies_ms=(1.0, 2.0, 3.0),
        wall_ms=10.0,
    )


def test_fingerprints_and_policy_spec_parsing(tmp_path: Path) -> None:
    fp1 = build_fingerprint(lockfile=ROOT / "uv.lock")
    fp2 = build_fingerprint(lockfile=ROOT / "uv.lock")
    assert fp1 == fp2
    assert len(fp1.code) == 64
    assert fp1.deps.startswith("uv.lock#")
    assert deps_fingerprint(tmp_path / "missing.lock") == "uv.lock#none"
    h_custom = inputs_fingerprint(scenarios=[{"scenario_id": "S001", "seed": 1}])
    assert len(h_custom) == 64

    p1 = parse_policy_spec("rolling_heuristic")
    assert (p1.policy_id, p1.policy_name, p1.config) == (
        "rolling_heuristic",
        "rolling_heuristic",
        None,
    )
    p2 = parse_policy_spec('roll_cfg=rolling_heuristic@{"horizon_min":20}')
    assert (p2.policy_id, p2.policy_name, p2.config) == (
        "roll_cfg",
        "rolling_heuristic",
        {"horizon_min": 20},
    )
    for bad in ("", "=rolling_heuristic", "bad=no_such_policy", "rolling_heuristic@[1,2]"):
        with pytest.raises((ValueError, UnknownPolicy)):
            parse_policy_spec(bad)

    with pytest.raises(LookupError):
        run_single_trial(
            __import__("portev.batch_eval.runner", fromlist=["TrialSpec"]).TrialSpec(
                scenario_id="MISSING",
                policy_id="fcfs_baseline",
                policy_name="fcfs_baseline",
                seed=1,
            )
        )


def test_paired_comparison_groups_and_preserves_unfavorable_results(tmp_path: Path) -> None:
    outcomes = [
        _outcome(
            "S001",
            "normal",
            "fcfs_baseline",
            1,
            on_time_pct=90.0,
            mean_tard=1.0,
            p90_tard=3.0,
            energy_per_task=12.0,
        ),
        _outcome(
            "S011",
            "peak",
            "fcfs_baseline",
            1,
            on_time_pct=75.0,
            mean_tard=4.0,
            p90_tard=10.0,
            energy_per_task=13.0,
        ),
        _outcome(
            "S021",
            "stress",
            "fcfs_baseline",
            1,
            on_time_pct=50.0,
            mean_tard=10.0,
            p90_tard=25.0,
            energy_per_task=15.0,
        ),
        # Candidate beats stress significantly, but performs slightly worse on normal.
        _outcome(
            "S001",
            "normal",
            "cand",
            1,
            on_time_pct=85.0,
            mean_tard=1.5,
            p90_tard=4.0,
            energy_per_task=12.5,
        ),
        _outcome(
            "S011",
            "peak",
            "cand",
            1,
            on_time_pct=85.0,
            mean_tard=2.0,
            p90_tard=6.0,
            energy_per_task=12.0,
        ),
        _outcome(
            "S021",
            "stress",
            "cand",
            1,
            on_time_pct=80.0,
            mean_tard=4.0,
            p90_tard=11.0,
            energy_per_task=13.0,
        ),
    ]
    report = build_report(
        outcomes,
        suite="synth",
        fingerprint=build_fingerprint(lockfile=ROOT / "uv.lock"),
        policies=("fcfs_baseline", "cand"),
        baseline="fcfs_baseline",
    )
    pair = report["paired_delta"]["cand-vs-fcfs_baseline"]
    assert pair["on_time_completion_rate_pct"]["mean"] == pytest.approx(11.667, abs=1e-3)
    assert pair["by_group"]["normal"]["on_time_completion_rate_pct"]["mean"] == pytest.approx(-5.0)
    assert pair["by_group"]["stress"]["mean_tardiness_min"]["mean"] == pytest.approx(-6.0)
    assert "normal" in pair["unfavorable"]
    assert any(r["metric"] == "on_time_completion_rate_pct" for r in pair["unfavorable"]["normal"])

    written = write_reports(tmp_path, report, outcomes)
    assert json.loads(written["json"].read_text(encoding="utf-8"))["suite"] == "synth"
    md = written["markdown"].read_text(encoding="utf-8")
    assert "Unfavorable deltas preserved verbatim" in md
    with written["csv"].open(encoding="utf-8", newline="") as handle:
        summary_rows = list(csv.DictReader(handle))
    assert any(r["section"] == "paired_delta" and r["group"] == "stress" for r in summary_rows)
    with written["trials_csv"].open(encoding="utf-8", newline="") as handle:
        trial_rows = list(csv.DictReader(handle))
    assert len(trial_rows) == 6


def test_cli_outputs_all_formats_on_subset_with_multiple_seeds(tmp_path: Path) -> None:
    rc = main(
        [
            "--suite",
            "smoke",
            "--scenarios",
            "S001,S003",
            "--policies",
            "fcfs_baseline,rolling_heuristic",
            "--seeds",
            "11,22",
            "--workers",
            "2",
            "--pack",
            str(DATASET),
            "--out",
            str(tmp_path),
        ]
    )
    assert rc == 0
    for filename in ("report.json", "report.csv", "trials.csv", "report.md"):
        assert (tmp_path / filename).is_file()
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["groups"]["all"]["scenarios"] == 2
    assert "rolling_heuristic-vs-fcfs_baseline" in report["paired_delta"]

    # Cover empty specs, empty latencies, regime filtering, and invalid scenario selectors.
    from portev.batch_eval.runner import execute_trials

    assert execute_trials([], {}) == []
    no_lat = build_report(
        [
            TrialOutcome(
                scenario_id="S001",
                load_regime="normal",
                policy_id="fcfs_baseline",
                seed=1,
                summary={"on_time_completion_rate_pct": 80.0, "reserve_violations": 0},
                latencies_ms=(),
                wall_ms=1.0,
            )
        ],
        suite="empty-lat",
        fingerprint=build_fingerprint(lockfile=ROOT / "uv.lock"),
        policies=("fcfs_baseline",),
    )
    assert no_lat["latency_ms"]["fcfs_baseline"]["p50"] is None
    normal_rep = run_batch_evaluation(
        suite="normal-only",
        scenarios_selector="normal",
        policy_tokens=("fcfs_baseline",),
        seeds_arg="scenario",
        pack_dir=DATASET,
        workers=1,
    )
    assert normal_rep["groups"]["all"]["scenarios"] == 10
    with pytest.raises(ValueError, match="unknown scenario ids"):
        run_batch_evaluation(
            scenarios_selector="NOPE-99",
            policy_tokens=("fcfs_baseline",),
            pack_dir=DATASET,
        )

    # Module invocation (`python -m portev.batch_eval --help`) works cleanly.
    help_run = subprocess.run(
        [sys.executable, "-m", "portev.batch_eval", "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--policies" in help_run.stdout


def test_30_scenarios_by_3_policies_completes_under_five_minutes(tmp_path: Path) -> None:
    """Acceptance gate: 30 scenarios x 3 policies runs cleanly within 300s."""
    t0 = time.perf_counter()
    report = run_batch_evaluation(
        suite="base-30-x3",
        scenarios_selector="all",
        policy_tokens=(
            "fcfs_baseline",
            "rolling_heuristic",
            'rolling_cfg=rolling_heuristic@{"mode":"baseline"}',
        ),
        baseline="fcfs_baseline",
        seeds_arg="scenario",
        pack_dir=DATASET,
        out_dir=tmp_path,
        workers=4,
    )
    elapsed_s = time.perf_counter() - t0
    assert elapsed_s < 300.0
    assert report["groups"]["all"]["scenarios"] == 30
    assert report["groups"]["normal"]["scenarios"] == 10
    assert report["groups"]["peak"]["scenarios"] == 10
    assert report["groups"]["stress"]["scenarios"] == 10

    fcfs = report["groups"]["all"]["metrics"]["fcfs_baseline"]
    roll = report["groups"]["all"]["metrics"]["rolling_heuristic"]
    assert fcfs["on_time_completion_rate_pct"] == pytest.approx(80.0, abs=0.02)
    assert fcfs["mean_tardiness_min"] == pytest.approx(5.611, abs=0.005)
    assert fcfs["energy_per_completed_task_kwh"] == pytest.approx(14.169, abs=0.005)
    assert fcfs["reserve_violations"] == 0.0

    assert roll["on_time_completion_rate_pct"] == pytest.approx(90.17, abs=0.02)
    assert roll["mean_tardiness_min"] == pytest.approx(2.194, abs=0.005)
    assert roll["energy_per_completed_task_kwh"] == pytest.approx(12.386, abs=0.005)
    assert roll["reserve_violations"] == 0.0
    assert report["latency_ms"]["rolling_heuristic"]["p95"] <= 2000.0
