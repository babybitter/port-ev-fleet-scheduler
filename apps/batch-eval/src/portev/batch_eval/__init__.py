"""Batch evaluation CLI package."""

from typing import TYPE_CHECKING

from portev.batch_eval.cli import run_batch_evaluation
from portev.batch_eval.fingerprint import EvaluationFingerprint, build_fingerprint
from portev.batch_eval.report import build_report, write_reports
from portev.batch_eval.runner import PolicySpec, TrialOutcome, TrialSpec, execute_trials

if TYPE_CHECKING:
    from portev.batch_eval.acceptance import (
        TargetVerdict,
        evaluate_480_quality_cases,
        evaluate_acceptance_targets,
        run_full_kpi_acceptance,
    )
    from portev.batch_eval.gate import GateResult, KpiThresholds, check_kpi_gate, run_kpi_gate


def __getattr__(name: str) -> object:
    # Lazily expose gate/acceptance helpers so ``python -m portev.batch_eval.<mod>`` does not warn.
    if name in {"GateResult", "KpiThresholds", "check_kpi_gate", "run_kpi_gate"}:
        from portev.batch_eval import gate

        return getattr(gate, name)
    if name in {
        "TargetVerdict",
        "evaluate_480_quality_cases",
        "evaluate_acceptance_targets",
        "run_full_kpi_acceptance",
    }:
        from portev.batch_eval import acceptance

        return getattr(acceptance, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "EvaluationFingerprint",
    "GateResult",
    "KpiThresholds",
    "PolicySpec",
    "TargetVerdict",
    "TrialOutcome",
    "TrialSpec",
    "build_fingerprint",
    "build_report",
    "check_kpi_gate",
    "evaluate_480_quality_cases",
    "evaluate_acceptance_targets",
    "execute_trials",
    "run_batch_evaluation",
    "run_full_kpi_acceptance",
    "run_kpi_gate",
    "write_reports",
]
