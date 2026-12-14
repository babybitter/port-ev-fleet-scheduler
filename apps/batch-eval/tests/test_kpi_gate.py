"""KPI regression gate tests: verifies passing baseline/prototype and catches regressions."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from portev.batch_eval.gate import KpiThresholds, check_kpi_gate, main, run_kpi_gate

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / "docs" / "数据集"


def test_kpi_gate_passes_on_clean_30_scenarios(tmp_path: Path) -> None:
    report, result = run_kpi_gate(pack_dir=DATASET, out_dir=tmp_path, workers=2)
    assert result.passed is True
    assert result.violations == ()
    assert set(result.checked_policies) == {"fcfs_baseline", "rolling_heuristic"}
    assert (tmp_path / "report.json").is_file()
    assert report["groups"]["all"]["metrics"]["rolling_heuristic"]["reserve_violations"] == 0.0

    rc = main(["--pack", str(DATASET), "--workers", "2"])
    assert rc == 0


def test_kpi_gate_blocks_degraded_safety_ontime_tardiness_energy_and_latency() -> None:
    degraded_report = {
        "groups": {
            "all": {
                "metrics": {
                    "fcfs_baseline": {
                        "on_time_completion_rate_pct": 79.0,
                        "reserve_violations": 1,
                    },
                    "rolling_heuristic": {
                        "on_time_completion_rate_pct": 88.0,
                        "mean_tardiness_min": 2.8,
                        "energy_per_completed_task_kwh": 13.0,
                        "reserve_violations": 2,
                    },
                }
            },
            "stress": {
                "metrics": {
                    "rolling_heuristic": {
                        "on_time_completion_rate_pct": 75.0,
                    }
                }
            },
        },
        "latency_ms": {
            "rolling_heuristic": {"p95": 2500.0},
        },
    }
    res = check_kpi_gate(degraded_report)
    assert res.passed is False
    joined = "\n".join(res.violations)
    assert "reserve_violations" in joined
    assert "replan_p95_ms" in joined
    assert "fcfs_baseline: on_time_completion_rate_pct" in joined
    assert "rolling_heuristic: on_time_completion_rate_pct" in joined
    assert "rolling_heuristic: mean_tardiness_min" in joined
    assert "rolling_heuristic: energy_per_completed_task_kwh" in joined
    assert "rolling_heuristic[stress]: on_time_completion_rate_pct" in joined

    missing_res = check_kpi_gate({"groups": {"all": {"metrics": {}}, "stress": {"metrics": {}}}})
    assert not missing_res.passed
    assert len(missing_res.violations) == 2

    # Verify strict threshold failure causes CLI exit code 1 with a JSON violation report.
    rc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from portev.batch_eval import gate\n"
                "from portev.dispatch import POLICIES, FcfsBaseline\n"
                "class DegradedRolling(FcfsBaseline):\n"
                "    name = 'rolling_heuristic'\n"
                "POLICIES._makers['rolling_heuristic'] = DegradedRolling\n"
                "sys.exit(gate.main(['--workers', '1']))\n"
            ),
        ],
        capture_output=True,
        text=True,
    )
    assert rc.returncode == 1, rc.stderr
    assert rc.stderr == ""
    out = json.loads(rc.stdout)
    assert out["gate"]["passed"] is False
    assert any("rolling_heuristic" in msg for msg in out["gate"]["violations"])

    # Also validate custom tight threshold fails cleanly.
    _, tight = run_kpi_gate(
        pack_dir=DATASET,
        workers=2,
        thresholds=KpiThresholds(min_prototype_on_time_pct=99.9),
    )
    assert tight.passed is False
