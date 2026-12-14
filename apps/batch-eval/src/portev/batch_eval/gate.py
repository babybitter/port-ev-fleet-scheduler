"""CI KPI regression gate: zero safety violations and on-time rate >= prototype baseline."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from portev.batch_eval.cli import DEFAULT_PACK, run_batch_evaluation

PROTOTYPE_ON_TIME_PCT = 90.166
PROTOTYPE_STRESS_ON_TIME_PCT = 80.75
PROTOTYPE_MEAN_TARDINESS_MIN = 2.194
PROTOTYPE_ENERGY_PER_TASK_KWH = 12.386
BASELINE_ON_TIME_PCT = 80.0
REPLAN_P95_BUDGET_MS = 2000.0


@dataclass(frozen=True, slots=True)
class KpiThresholds:
    """Minimum safety, effectiveness, and latency floors enforced in CI."""

    max_reserve_violations: int = 0
    min_baseline_on_time_pct: float = BASELINE_ON_TIME_PCT - 0.01
    min_prototype_on_time_pct: float = PROTOTYPE_ON_TIME_PCT - 0.01
    min_prototype_stress_on_time_pct: float = PROTOTYPE_STRESS_ON_TIME_PCT - 0.01
    max_prototype_mean_tardiness_min: float = PROTOTYPE_MEAN_TARDINESS_MIN + 0.005
    max_prototype_energy_per_task_kwh: float = PROTOTYPE_ENERGY_PER_TASK_KWH + 0.005
    max_replan_p95_ms: float = REPLAN_P95_BUDGET_MS


@dataclass(frozen=True, slots=True)
class GateResult:
    """Outcome of checking a batch evaluation report against KPI thresholds."""

    passed: bool
    violations: tuple[str, ...]
    checked_policies: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "violations": list(self.violations),
            "checked_policies": list(self.checked_policies),
        }


def check_kpi_gate(
    report: Mapping[str, Any],
    *,
    baseline_policy: str = "fcfs_baseline",
    target_policy: str = "rolling_heuristic",
    thresholds: KpiThresholds = KpiThresholds(),
) -> GateResult:
    """Verify safety invariants (zero violations) and prototype KPI parity/latency floors."""
    violations: list[str] = []
    checked: list[str] = []
    all_metrics = report.get("groups", {}).get("all", {}).get("metrics", {})
    stress_metrics = report.get("groups", {}).get("stress", {}).get("metrics", {})
    latencies = report.get("latency_ms", {})

    for policy_id, metrics in all_metrics.items():
        checked.append(policy_id)
        reserve = float(metrics.get("reserve_violations", 0.0))
        if reserve > thresholds.max_reserve_violations:
            violations.append(
                f"{policy_id}: reserve_violations={reserve} > {thresholds.max_reserve_violations}"
            )
        p95 = latencies.get(policy_id, {}).get("p95")
        if p95 is not None and float(p95) > thresholds.max_replan_p95_ms:
            violations.append(f"{policy_id}: replan_p95_ms={p95} > {thresholds.max_replan_p95_ms}")

    if baseline_policy not in all_metrics:
        violations.append(f"missing baseline policy metrics: {baseline_policy}")
    else:
        base_ot = float(all_metrics[baseline_policy].get("on_time_completion_rate_pct", 0.0))
        if base_ot < thresholds.min_baseline_on_time_pct:
            violations.append(
                f"{baseline_policy}: on_time_completion_rate_pct={base_ot:.3f} "
                f"< {thresholds.min_baseline_on_time_pct:.3f}"
            )

    if target_policy not in all_metrics:
        violations.append(f"missing target policy metrics: {target_policy}")
    else:
        tgt = all_metrics[target_policy]
        tgt_ot = float(tgt.get("on_time_completion_rate_pct", 0.0))
        if tgt_ot < thresholds.min_prototype_on_time_pct:
            violations.append(
                f"{target_policy}: on_time_completion_rate_pct={tgt_ot:.3f} "
                f"< {thresholds.min_prototype_on_time_pct:.3f}"
            )
        tgt_tard = float(tgt.get("mean_tardiness_min", 0.0))
        if tgt_tard > thresholds.max_prototype_mean_tardiness_min:
            violations.append(
                f"{target_policy}: mean_tardiness_min={tgt_tard:.3f} "
                f"> {thresholds.max_prototype_mean_tardiness_min:.3f}"
            )
        tgt_en = float(tgt.get("energy_per_completed_task_kwh", 0.0))
        if tgt_en > thresholds.max_prototype_energy_per_task_kwh:
            violations.append(
                f"{target_policy}: energy_per_completed_task_kwh={tgt_en:.3f} "
                f"> {thresholds.max_prototype_energy_per_task_kwh:.3f}"
            )

    if target_policy in stress_metrics:
        stress_ot = float(stress_metrics[target_policy].get("on_time_completion_rate_pct", 0.0))
        if stress_ot < thresholds.min_prototype_stress_on_time_pct:
            violations.append(
                f"{target_policy}[stress]: on_time_completion_rate_pct={stress_ot:.3f} "
                f"< {thresholds.min_prototype_stress_on_time_pct:.3f}"
            )

    return GateResult(
        passed=not violations,
        violations=tuple(violations),
        checked_policies=tuple(checked),
    )


def run_kpi_gate(
    *,
    pack_dir: Path = DEFAULT_PACK,
    out_dir: Path | None = None,
    workers: int | None = None,
    thresholds: KpiThresholds = KpiThresholds(),
) -> tuple[dict[str, Any], GateResult]:
    """Run 30 scenarios across baseline + prototype heuristic and enforce regression thresholds."""
    report = run_batch_evaluation(
        suite="ci-kpi-gate",
        scenarios_selector="all",
        policy_tokens=("fcfs_baseline", "rolling_heuristic"),
        baseline="fcfs_baseline",
        seeds_arg="scenario",
        pack_dir=pack_dir,
        out_dir=out_dir,
        workers=workers,
    )
    result = check_kpi_gate(report, thresholds=thresholds)
    return report, result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portev.batch_eval.gate",
        description="Enforce safety and KPI regression thresholds across the 30 scenarios.",
    )
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Path to data pack.")
    parser.add_argument("--out", type=Path, default=None, help="Optional output report dir.")
    parser.add_argument("--workers", type=int, default=None, help="Worker process count.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report, result = run_kpi_gate(
        pack_dir=args.pack,
        out_dir=args.out,
        workers=args.workers,
    )
    payload = {
        "gate": result.to_dict(),
        "metrics": report["groups"]["all"]["metrics"],
        "stress": report["groups"]["stress"]["metrics"],
        "latency_ms": report["latency_ms"],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if result.passed else 1


if __name__ == "__main__":
    sys.exit(main())
