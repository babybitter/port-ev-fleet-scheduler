"""Command-line entry for running leased batch evaluations and writing reports."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from portev.batch_eval.fingerprint import build_fingerprint
from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.batch_eval.report import build_report, write_reports
from portev.batch_eval.runner import (
    PolicySpec,
    TrialOutcome,
    TrialSpec,
    execute_trials,
    parse_policy_spec,
)
from portev.persistence import evaluations
from portev.persistence.config import database_url
from portev.persistence.engine import create_db_engine
from portev.persistence.evaluations import TrialKey
from portev.persistence.pack import read_pack

DEFAULT_PACK = Path("docs") / "数据集"
LEASE_SECONDS = 300.0


def _select_scenarios(raw_scenarios: dict[str, dict[str, Any]], selector: str) -> list[str]:
    text = selector.strip()
    if text == "all":
        return sorted(raw_scenarios)
    if text in ("normal", "peak", "stress"):
        return sorted(sid for sid, data in raw_scenarios.items() if data.get("load_regime") == text)
    chosen = [part.strip() for part in text.split(",") if part.strip()]
    missing = [sid for sid in chosen if sid not in raw_scenarios]
    if missing:
        raise ValueError(f"unknown scenario ids: {', '.join(missing)}")
    return chosen


def _parse_seeds(seed_arg: str) -> list[int]:
    text = seed_arg.strip()
    if text == "scenario":
        return []
    return [int(part.strip()) for part in text.split(",") if part.strip()]


def _planned_trial_keys(
    scenario_ids: Sequence[str],
    policies: Sequence[str],
    explicit_seeds: Sequence[int],
    raw_scenarios: dict[str, dict[str, Any]],
) -> list[TrialKey]:
    keys: list[TrialKey] = []
    for sid in scenario_ids:
        scenario_seeds = explicit_seeds or [int(raw_scenarios[sid]["seed"])]
        for pid in policies:
            for seed_val in scenario_seeds:
                keys.append(TrialKey(sid, pid, seed_val))
    return keys


def run_batch_evaluation(
    *,
    suite: str = "base-30",
    scenarios_selector: str = "all",
    policy_tokens: Sequence[str] = ("fcfs_baseline", "rolling_heuristic"),
    baseline: str | None = "fcfs_baseline",
    seeds_arg: str = "scenario",
    pack_dir: Path = DEFAULT_PACK,
    out_dir: Path | None = None,
    workers: int | None = None,
    use_db: bool = False,
    db_url: str | None = None,
    resume_job_id: str | None = None,
    lease_seconds: float = LEASE_SECONDS,
) -> dict[str, Any]:
    """Run batch evaluation over ``scenarios x policies x seeds`` with optional DB lease."""
    pack = read_pack(pack_dir)
    raw_scenarios = contracts_from_pack(pack)
    selected_ids = _select_scenarios(raw_scenarios, scenarios_selector)
    specs_by_policy: list[PolicySpec] = [parse_policy_spec(tok) for tok in policy_tokens]
    policy_map = {spec.policy_id: spec for spec in specs_by_policy}
    ordered_policies = [spec.policy_id for spec in specs_by_policy]

    explicit_seeds = _parse_seeds(seeds_arg)
    effective_seeds = explicit_seeds or sorted(
        {int(raw_scenarios[sid]["seed"]) for sid in selected_ids}
    )
    worker_count = workers or min(4, os.cpu_count() or 2)

    if use_db or resume_job_id is not None:
        engine = create_db_engine(db_url or database_url())
        try:
            if resume_job_id is None:
                planned = _planned_trial_keys(
                    selected_ids, ordered_policies, explicit_seeds, raw_scenarios
                )
                with engine.begin() as conn:
                    job_id = evaluations.enqueue_job(
                        conn,
                        suite=suite,
                        seeds=effective_seeds,
                        scenario_ids=selected_ids,
                        policies=ordered_policies,
                        trials=planned,
                    )
            else:
                job_id = resume_job_id

            with engine.begin() as conn:
                claimed = evaluations.claim_job(conn, job_id=job_id, lease_seconds=lease_seconds)
                if claimed is None:
                    raise RuntimeError(f"evaluation job {job_id!r} could not be claimed")
                pending = evaluations.pending_trials(conn, job_id)
                existing_rows = evaluations.list_trials(conn, job_id)

            trial_specs = [
                TrialSpec(
                    scenario_id=key.scenario_id,
                    policy_id=key.policy_id,
                    policy_name=policy_map[key.policy_id].policy_name,
                    seed=key.seed,
                    config=policy_map[key.policy_id].config,
                )
                for key in pending
            ]
            artifacts = str(out_dir) if out_dir is not None else None

            def _record(outcome: TrialOutcome) -> None:
                with engine.begin() as conn:
                    evaluations.record_trial(
                        conn,
                        job_id=job_id,
                        scenario_id=outcome.scenario_id,
                        policy_id=outcome.policy_id,
                        seed=outcome.seed,
                        metrics=outcome.summary,
                        artifacts_path=artifacts,
                    )
                    evaluations.renew_lease(conn, job_id, lease_seconds=lease_seconds)

            try:
                fresh_outcomes = execute_trials(
                    trial_specs,
                    raw_scenarios,
                    workers=worker_count,
                    on_trial=_record,
                )
            except Exception:
                with engine.begin() as conn:
                    evaluations.finish_job(conn, job_id, status="failed")
                raise

            with engine.begin() as conn:
                evaluations.finish_job(conn, job_id, status="completed")

            fresh_by_key = {(o.scenario_id, o.policy_id, o.seed): o for o in fresh_outcomes}
            outcomes: list[TrialOutcome] = []
            for row in existing_rows:
                triple = (row["scenario_id"], row["policy_id"], int(row["seed"]))
                if triple in fresh_by_key:
                    outcomes.append(fresh_by_key[triple])
                elif row["metrics"] is not None:
                    lat = row["metrics"].get("replan_latency_ms") or {}
                    outcomes.append(
                        TrialOutcome(
                            scenario_id=row["scenario_id"],
                            load_regime=str(raw_scenarios[row["scenario_id"]]["load_regime"]),
                            policy_id=row["policy_id"],
                            seed=int(row["seed"]),
                            summary=dict(row["metrics"]),
                            latencies_ms=tuple(
                                float(lat[k])
                                for k in ("p50", "p95", "max")
                                if lat.get(k) is not None
                            ),
                            wall_ms=0.0,
                        )
                    )
        finally:
            engine.dispose()
    else:
        job_id = None
        planned = _planned_trial_keys(selected_ids, ordered_policies, explicit_seeds, raw_scenarios)
        trial_specs = [
            TrialSpec(
                scenario_id=key.scenario_id,
                policy_id=key.policy_id,
                policy_name=policy_map[key.policy_id].policy_name,
                seed=key.seed,
                config=policy_map[key.policy_id].config,
            )
            for key in planned
        ]
        outcomes = execute_trials(trial_specs, raw_scenarios, workers=worker_count)

    fp = build_fingerprint(pack=pack)
    report = build_report(
        outcomes,
        suite=suite,
        fingerprint=fp,
        policies=ordered_policies,
        baseline=baseline,
    )
    if job_id is not None:
        report["evaluation_job_id"] = job_id
        report["seeds_requested"] = effective_seeds
    if out_dir is not None:
        written = write_reports(out_dir, report, outcomes)
        report["artifacts"] = {k: str(v) for k, v in written.items()}
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portev.batch_eval",
        description="Run batch evaluation across scenarios x policies x seeds.",
    )
    parser.add_argument("--suite", default="base-30", help="Evaluation suite name.")
    parser.add_argument(
        "--scenarios",
        default="all",
        help="Scenario selector: 'all', regime ('normal'/'peak'/'stress'), or comma-separated ids.",
    )
    parser.add_argument(
        "--policies",
        default="fcfs_baseline,rolling_heuristic",
        help="Comma-separated policy specs (e.g. fcfs_baseline,rolling_heuristic).",
    )
    parser.add_argument(
        "--baseline", default="fcfs_baseline", help="Baseline policy for paired deltas."
    )
    parser.add_argument(
        "--seeds",
        default="scenario",
        help="'scenario' to use each scenario's dataset seed, or comma-separated ints.",
    )
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK, help="Path to data pack.")
    parser.add_argument(
        "--out", type=Path, default=None, help="Output directory for JSON/CSV/MD reports."
    )
    parser.add_argument("--workers", type=int, default=None, help="Worker process count.")
    parser.add_argument(
        "--db", action="store_true", help="Record leased evaluation_job/trial rows in PostgreSQL."
    )
    parser.add_argument("--database-url", default=None, help="Explicit SQLAlchemy database URL.")
    parser.add_argument(
        "--resume-job", default=None, help="Existing evaluation job_id to claim/resume."
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    policy_tokens = [tok.strip() for tok in args.policies.split(",") if tok.strip()]
    report = run_batch_evaluation(
        suite=args.suite,
        scenarios_selector=args.scenarios,
        policy_tokens=policy_tokens,
        baseline=args.baseline,
        seeds_arg=args.seeds,
        pack_dir=args.pack,
        out_dir=args.out,
        workers=args.workers,
        use_db=args.db,
        db_url=args.database_url,
        resume_job_id=args.resume_job,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0
