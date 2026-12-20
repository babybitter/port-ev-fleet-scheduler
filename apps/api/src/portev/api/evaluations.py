"""Asynchronous leased batch evaluation routes and background execution store.

To preserve strict API module isolation, this module never imports ``portev.sim``,
``portev.dispatch``, ``portev.eval``, or ``portev.batch_eval`` at module import time.
All simulation and report-building calls are lazily imported inside background worker
threads managed by :class:`EvaluationJobStore`, reusing the exact same
``run_single_trial`` and ``build_report`` functions as ``python -m portev.batch_eval``.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, select

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.persistence import evaluations, scenarios
from portev.persistence.evaluations import TrialKey
from portev.persistence.master_data import Scenario as ScenarioRow

evaluations_router = APIRouter(prefix="/evaluations", tags=["evaluations"])

ExportFormat = Literal["json", "csv", "csv_zh", "trials_csv", "markdown"]
LEASE_SECONDS = 300.0
LOG = logging.getLogger("portev.api")


class EvaluationCreateRequest(BaseModel):
    """Request body to enqueue an asynchronous leased batch evaluation job."""

    model_config = ConfigDict(extra="forbid")

    suite: str = Field(default="web-eval", min_length=1, max_length=128)
    scenario_ids: list[str] = Field(min_length=1)
    policies: list[str] = Field(min_length=1)
    baseline: str | None = None
    seeds: list[int] = Field(default_factory=list)
    workers: int = Field(default=2, ge=1, le=8)


class EvaluationAccepted(BaseModel):
    """202 response returned immediately after persisting and queueing an evaluation job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    suite: str
    status: Literal["queued"] = "queued"
    total_trials: int


class EvaluationProgress(BaseModel):
    """Live progress counters computed from persisted ``evaluation_trial`` rows."""

    model_config = ConfigDict(extra="forbid")

    total_trials: int
    completed_trials: int
    pending_trials: int
    progress_pct: float


class EvaluationJobSummary(BaseModel):
    """Summary row for ``GET /api/v1/evaluations``."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    suite: str
    status: str
    seeds: list[int]
    policies: list[str]
    scenario_ids: list[str]
    lease_until: str | None
    progress: EvaluationProgress


class EvaluationDetailResponse(EvaluationJobSummary):
    """Full evaluation job detail including trials, group metrics, paired deltas & fingerprints."""

    model_config = ConfigDict(extra="forbid")

    report: dict[str, Any] | None = None


def _fingerprint_inputs_from_db(conn: Connection, scenario_ids: Sequence[str]) -> str:
    from portev.batch_eval.fingerprint import inputs_fingerprint

    pack_hashes = sorted(
        {
            str(h)
            for h in conn.execute(
                select(ScenarioRow.pack_hash).where(ScenarioRow.scenario_id.in_(scenario_ids))
            )
            .scalars()
            .all()
            if h
        }
    )
    if len(pack_hashes) == 1:
        return pack_hashes[0]
    return inputs_fingerprint(
        scenarios=[{"pack_hashes": pack_hashes, "scenarios": list(scenario_ids)}]
    )


def _build_and_cache_report(
    conn: Connection,
    *,
    job_id: str,
    suite: str,
    baseline: str | None,
    state_dir: Path,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Build a report identical to ``portev.batch_eval.report.build_report`` from DB trials."""
    trials = evaluations.list_trials(conn, job_id)
    if not trials or any(t["metrics"] is None for t in trials):
        return None, trials

    from portev.batch_eval.fingerprint import (
        EvaluationFingerprint,
        code_fingerprint,
        deps_fingerprint,
    )
    from portev.batch_eval.report import build_report
    from portev.batch_eval.runner import TrialOutcome

    scenario_ids = sorted({str(t["scenario_id"]) for t in trials})
    policies = list(dict.fromkeys(str(t["policy_id"]) for t in trials))
    regimes = {
        str(row["scenario_id"]): str(row["load_regime"])
        for row in conn.execute(
            select(ScenarioRow.scenario_id, ScenarioRow.load_regime).where(
                ScenarioRow.scenario_id.in_(scenario_ids)
            )
        )
        .mappings()
        .all()
    }

    # Reuse cached report.json when present so exact decision latency arrays are preserved.
    out_dir = state_dir / "evaluations" / job_id
    report_path = out_dir / "report.json"
    if report_path.is_file():
        cached = json.loads(report_path.read_text(encoding="utf-8"))
        if (
            cached.get("suite") == suite
            and cached.get("policies") == policies
            and (baseline is None or cached.get("baseline") == baseline)
        ):
            return {**cached, "job_id": job_id}, trials

    outcomes = [
        TrialOutcome(
            scenario_id=str(t["scenario_id"]),
            load_regime=regimes.get(str(t["scenario_id"]), "normal"),
            policy_id=str(t["policy_id"]),
            seed=int(t["seed"]),
            summary=dict(t["metrics"]),
            latencies_ms=(),
            wall_ms=0.0,
        )
        for t in trials
    ]
    fp = EvaluationFingerprint(
        code=code_fingerprint(),
        inputs=_fingerprint_inputs_from_db(conn, scenario_ids),
        deps=deps_fingerprint(),
    )
    report = build_report(
        outcomes, suite=suite, fingerprint=fp, policies=policies, baseline=baseline
    )
    return {**report, "job_id": job_id}, trials


def _summarize_job(job: Mapping[str, Any], trials: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total = len(trials)
    completed = sum(1 for t in trials if t["metrics"] is not None)
    pct = round((completed / total) * 100.0, 1) if total else 100.0
    policies = list(dict.fromkeys(str(t["policy_id"]) for t in trials))
    scenario_ids = sorted({str(t["scenario_id"]) for t in trials})
    return {
        "job_id": str(job["job_id"]),
        "suite": str(job["suite"]),
        "status": str(job["status"]),
        "seeds": [int(s) for s in job["seeds"]],
        "policies": policies,
        "scenario_ids": scenario_ids,
        "lease_until": None if job["lease_until"] is None else job["lease_until"].isoformat(),
        "progress": {
            "total_trials": total,
            "completed_trials": completed,
            "pending_trials": total - completed,
            "progress_pct": pct,
        },
    }


class EvaluationJobStore:
    """Bounded background executor driving leased ``evaluation_job`` rows."""

    def __init__(self, *, max_workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="portev-eval",
        )

    def submit(
        self,
        *,
        engine: Any,
        state_dir: Path,
        body: EvaluationCreateRequest,
        capabilities: Any,
    ) -> EvaluationAccepted:
        known_policies = {p.name for p in capabilities.policies}
        unknown_policies = [p for p in body.policies if p not in known_policies]
        if unknown_policies:
            raise ApiError(
                422,
                "validation_error",
                f"Unknown policies: {', '.join(unknown_policies)}.",
            )

        if body.baseline is not None and body.baseline not in body.policies:
            raise ApiError(422, "validation_error", "The baseline must be a participating policy.")
        requested_ids = list(dict.fromkeys(body.scenario_ids))
        with engine.connect() as conn:
            existing_rows = (
                conn.execute(
                    select(ScenarioRow.scenario_id, ScenarioRow.seed).where(
                        ScenarioRow.scenario_id.in_(requested_ids)
                    )
                )
                .mappings()
                .all()
            )
        seed_by_scenario = {str(r["scenario_id"]): int(r["seed"]) for r in existing_rows}
        missing = [sid for sid in requested_ids if sid not in seed_by_scenario]
        if missing:
            raise ApiError(404, "not_found", f"Unknown scenario_ids: {', '.join(missing)}.")

        explicit_seeds = list(dict.fromkeys(int(s) for s in body.seeds))
        planned: list[TrialKey] = []
        for sid in requested_ids:
            scenario_seeds = explicit_seeds or [seed_by_scenario[sid]]
            for policy_id in dict.fromkeys(body.policies):
                for seed_val in scenario_seeds:
                    planned.append(TrialKey(sid, policy_id, seed_val))
        effective_seeds = sorted({t.seed for t in planned})

        with engine.begin() as conn:
            job_id = evaluations.enqueue_job(
                conn,
                suite=body.suite,
                baseline=body.baseline or body.policies[0],
                seeds=effective_seeds,
                scenario_ids=requested_ids,
                policies=body.policies,
                trials=planned,
            )

        dsn = engine.url.render_as_string(hide_password=False)
        self._executor.submit(
            self._run_job,
            job_id,
            dsn,
            state_dir,
            body.workers,
        )
        return EvaluationAccepted(
            job_id=job_id,
            suite=body.suite,
            status="queued",
            total_trials=len(planned),
        )

    def _run_job(
        self,
        job_id: str,
        dsn: str,
        state_dir: Path,
        workers: int,
    ) -> None:
        from portev.batch_eval.fingerprint import (
            EvaluationFingerprint,
            code_fingerprint,
            deps_fingerprint,
        )
        from portev.batch_eval.report import build_report, write_reports
        from portev.batch_eval.runner import (
            TrialOutcome,
            TrialSpec,
            execute_trials,
            run_single_trial,
        )
        from portev.persistence.engine import create_db_engine

        engine = create_db_engine(dsn)
        try:
            with engine.begin() as conn:
                claimed = evaluations.claim_job(conn, job_id=job_id, lease_seconds=LEASE_SECONDS)
                if claimed is None:
                    return
                pending = evaluations.pending_trials(conn, job_id)
                raw_scenarios: dict[str, dict[str, Any]] = {}
                for sid in sorted({k.scenario_id for k in pending}):
                    sc = scenarios.scenario_of(conn, sid)
                    if sc is not None:
                        raw_scenarios[sid] = sc

            trial_specs = [
                TrialSpec(
                    scenario_id=key.scenario_id,
                    policy_id=key.policy_id,
                    policy_name=key.policy_id,
                    seed=key.seed,
                )
                for key in pending
            ]

            def _record(outcome: TrialOutcome) -> None:
                with engine.begin() as conn:
                    evaluations.record_trial(
                        conn,
                        job_id=job_id,
                        scenario_id=outcome.scenario_id,
                        policy_id=outcome.policy_id,
                        seed=outcome.seed,
                        metrics=outcome.summary,
                    )
                    evaluations.renew_lease(conn, job_id, lease_seconds=LEASE_SECONDS)

            if workers <= 1 or len(trial_specs) <= 1:
                fresh: list[TrialOutcome] = []
                for spec in trial_specs:
                    outcome = run_single_trial(spec, raw_scenarios[spec.scenario_id])
                    _record(outcome)
                    fresh.append(outcome)
            else:
                fresh = execute_trials(
                    trial_specs,
                    raw_scenarios,
                    workers=workers,
                    on_trial=_record,
                )

            with engine.begin() as conn:
                all_trials = evaluations.list_trials(conn, job_id)
                regimes = {
                    str(row["scenario_id"]): str(row["load_regime"])
                    for row in conn.execute(
                        select(ScenarioRow.scenario_id, ScenarioRow.load_regime).where(
                            ScenarioRow.scenario_id.in_(
                                sorted({str(t["scenario_id"]) for t in all_trials})
                            )
                        )
                    )
                    .mappings()
                    .all()
                }
                fresh_map = {(o.scenario_id, o.policy_id, o.seed): o for o in fresh}
                outcomes: list[TrialOutcome] = []
                for row in all_trials:
                    triple = (str(row["scenario_id"]), str(row["policy_id"]), int(row["seed"]))
                    if triple in fresh_map:
                        outcomes.append(fresh_map[triple])
                    else:
                        outcomes.append(
                            TrialOutcome(
                                scenario_id=triple[0],
                                load_regime=regimes.get(triple[0], "normal"),
                                policy_id=triple[1],
                                seed=triple[2],
                                summary=dict(row["metrics"]),
                                latencies_ms=(),
                                wall_ms=0.0,
                            )
                        )
                policies = list(dict.fromkeys(o.policy_id for o in outcomes))
                sids = sorted({o.scenario_id for o in outcomes})
                fp = EvaluationFingerprint(
                    code=code_fingerprint(),
                    inputs=_fingerprint_inputs_from_db(conn, sids),
                    deps=deps_fingerprint(),
                )
                report = build_report(
                    outcomes,
                    suite=claimed.suite,
                    fingerprint=fp,
                    policies=policies,
                    baseline=claimed.baseline,
                )
                out_dir = state_dir / "evaluations" / job_id
                write_reports(out_dir, report, outcomes)
                evaluations.record_trial(
                    conn,
                    job_id=job_id,
                    scenario_id=outcomes[0].scenario_id,
                    policy_id=outcomes[0].policy_id,
                    seed=outcomes[0].seed,
                    metrics=outcomes[0].summary,
                    artifacts_path=str(out_dir),
                )
                evaluations.finish_job(conn, job_id, status="completed")
        except Exception:
            LOG.exception("evaluation job %s failed during background execution", job_id)
            with engine.begin() as conn:
                evaluations.finish_job(conn, job_id, status="failed")
        finally:
            engine.dispose()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


_SUMMARY_METRICS = {
    "completion_rate_pct": "任务完成率（%）",  # noqa: RUF001
    "on_time_completion_rate_pct": "准时完成率（%）",  # noqa: RUF001
    "mean_tardiness_min": "平均任务延误时间（分钟）",  # noqa: RUF001
    "p90_tardiness_min": "任务延误时间第90百分位数（分钟）",  # noqa: RUF001
    "mean_charge_wait_min_per_session": "每次充电平均等待时间（分钟）",  # noqa: RUF001
    "total_charge_queue_min": "充电排队总时间（分钟）",  # noqa: RUF001
    "total_energy_used_kwh": "总耗电量（千瓦时）",  # noqa: RUF001
    "energy_per_completed_task_kwh": "每项已完成任务平均耗电量（千瓦时）",  # noqa: RUF001
    "total_charge_delivered_kwh": "总充电量（千瓦时）",  # noqa: RUF001
    "reserve_violations": "电量安全余量违规次数",
    "unassigned_tasks": "未分配任务数",
    "energy_cost": "充电总电费（元）",  # noqa: RUF001
    "peak_charge_power_kw": "充电峰值功率（千瓦）",  # noqa: RUF001
    "vehicle_utilization_pct": "车辆利用率（%）",  # noqa: RUF001
    "quality_handling_rate_pct": "数据质量问题正确处理率（%）",  # noqa: RUF001
}

_SUMMARY_GROUPS = {
    "all": "全部场景",
    "normal": "正常负荷",
    "peak": "峰值负荷",
    "stress": "压力负荷",
}
_SUMMARY_POLICIES = {
    "fcfs_baseline": "先到先服务",
    "rolling_heuristic": "滚动启发式",
    "joint_rolling": "联合滚动",
    "cpsat_rolling": "约束规划联合滚动",
    "rl_policy": "强化学习",
}


def _summary_pair(pair: str) -> str:
    candidate, sep, baseline = pair.partition("-vs-")
    if not sep:
        return pair
    names = _SUMMARY_POLICIES
    return (
        f"{names.get(candidate, candidate)}减{names.get(baseline, baseline)}"
        "（实验组减对照组）"  # noqa: RUF001
    )


def _render_export(
    report: Mapping[str, Any],
    trials: Sequence[Mapping[str, Any]],
    fmt: ExportFormat,
    *,
    state_dir: Path,
) -> tuple[str, str, str]:
    """Serialize an evaluation report in JSON, summary CSV, trials CSV, or Markdown."""
    from portev.batch_eval.report import METRICS, write_reports

    if fmt == "json":
        return (
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            "application/json",
            f"{report['suite']}-report.json",
        )
    if fmt == "csv_zh":
        # Localize the machine export so the two paths cannot disagree on measurements.
        source, media, _ = _render_export(report, trials, "csv", state_dir=state_dir)
        out = io.StringIO()
        out.write("\ufeff")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(
            [
                "数据类型",
                "场景分组",
                "调度策略或对比方式",
                "评价指标",
                "平均值",
                "第90百分位数",
                "最小值",
                "最大值",
                "样本数",
            ]
        )
        for row in csv.DictReader(io.StringIO(source)):
            policy = row["policy_or_pair"]
            metric = _SUMMARY_METRICS.get(row["metric"], row["metric"])
            if row["section"] == "paired_delta":
                kind = "配对差值"
                label = _summary_pair(policy)
                metric = metric.replace("%", "百分点")
            else:
                kind = "分组指标"
                role = "对照组" if policy == report["baseline"] else "实验组"
                label = f"{_SUMMARY_POLICIES.get(policy, policy)} ({role})"
            writer.writerow(
                [
                    kind,
                    _SUMMARY_GROUPS.get(row["group"], row["group"]),
                    label,
                    metric,
                    row["mean"],
                    row["p90"],
                    row["min"],
                    row["max"],
                    row["n"],
                ]
            )
        return out.getvalue(), media, f"{report['suite']}-summary-zh.csv"
    if fmt == "csv":
        buf = io.StringIO()
        fields = ["section", "group", "policy_or_pair", "metric", "mean", "p90", "min", "max", "n"]
        writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for group, body in report["groups"].items():
            for pol, metric_map in body["metrics"].items():
                p90_map = body.get("p90", {}).get(pol, {})
                for metric, mean in metric_map.items():
                    writer.writerow(
                        {
                            "section": "group_metric",
                            "group": group,
                            "policy_or_pair": pol,
                            "metric": metric,
                            "mean": mean,
                            "p90": p90_map.get(metric, ""),
                            "min": "",
                            "max": "",
                            "n": body["scenarios"],
                        }
                    )
        for pair, payload in report["paired_delta"].items():
            for metric in METRICS:
                entry = payload.get(metric)
                if entry is not None:
                    writer.writerow(
                        {
                            "section": "paired_delta",
                            "group": "all",
                            "policy_or_pair": pair,
                            "metric": metric,
                            "mean": entry["mean"],
                            "p90": entry["p90"],
                            "min": entry["min"],
                            "max": entry["max"],
                            "n": entry["n"],
                        }
                    )
        return buf.getvalue(), "text/csv; charset=utf-8", f"{report['suite']}-summary.csv"
    if fmt == "trials_csv":
        buf = io.StringIO()
        fields = ["scenario_id", "policy_id", "seed", *METRICS]
        writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for trial in trials:
            metrics = trial["metrics"] or {}
            writer.writerow(
                {
                    "scenario_id": trial["scenario_id"],
                    "policy_id": trial["policy_id"],
                    "seed": trial["seed"],
                    **{m: metrics.get(m, "") for m in METRICS},
                }
            )
        return buf.getvalue(), "text/csv; charset=utf-8", f"{report['suite']}-trials.csv"

    # Markdown export written under state_dir so repeat downloads avoid host temp.
    from portev.batch_eval.runner import TrialOutcome

    out_dir = state_dir / "evaluations" / str(report.get("job_id") or report["suite"])
    md_path = out_dir / "report.md"
    if not md_path.is_file():
        outcomes = [
            TrialOutcome(
                scenario_id=str(t["scenario_id"]),
                load_regime="normal",
                policy_id=str(t["policy_id"]),
                seed=int(t["seed"]),
                summary=dict(t["metrics"] or {}),
                latencies_ms=(),
                wall_ms=0.0,
            )
            for t in trials
        ]
        write_reports(out_dir, report, outcomes)
    return (
        md_path.read_text(encoding="utf-8"),
        "text/markdown; charset=utf-8",
        f"{report['suite']}-report.md",
    )


@evaluations_router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=EvaluationAccepted,
    responses=error_responses(401, 403, 404, 422),
    summary="Launch an asynchronous leased batch evaluation job",
    description=(
        "Persists a new `evaluation_job` and its `evaluation_trial` rows, executes trials "
        "asynchronously in the background using the same engine as `python -m portev.batch_eval`, "
        "and returns 202 with the job handle."
    ),
)
def create_evaluation(
    body: EvaluationCreateRequest,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
) -> EvaluationAccepted:
    store: EvaluationJobStore = request.app.state.evaluation_jobs
    capabilities = request.app.state.capabilities.get()
    return store.submit(
        engine=request.app.state.engine,
        state_dir=request.app.state.settings.state_dir,
        body=body,
        capabilities=capabilities,
    )


@evaluations_router.get(
    "",
    response_model=list[EvaluationJobSummary],
    responses=error_responses(422),
    summary="List recent batch evaluation jobs",
    description="Returns recent leased evaluation jobs newest-first with live trial progress.",
)
def list_evaluations(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
) -> list[EvaluationJobSummary]:
    with request.app.state.engine.connect() as conn:
        jobs = evaluations.list_jobs(conn, limit=limit)
        return [
            EvaluationJobSummary.model_validate(
                _summarize_job(job, evaluations.list_trials(conn, str(job["job_id"])))
            )
            for job in jobs
        ]


@evaluations_router.get(
    "/{eval_id}",
    response_model=EvaluationDetailResponse,
    responses=error_responses(404, 422),
    summary="Read batch evaluation job progress, group metrics, paired deltas, and fingerprints",
    description="Returns live progress, lease status, trials, and full report once completed.",
)
def read_evaluation(eval_id: str, request: Request) -> EvaluationDetailResponse:
    with request.app.state.engine.connect() as conn:
        job = evaluations.get_job(conn, eval_id)
        if job is None:
            raise ApiError(404, "not_found", f"There is no evaluation job {eval_id!r}.")
        report, trials = _build_and_cache_report(
            conn,
            job_id=eval_id,
            suite=str(job["suite"]),
            baseline=job["baseline"],
            state_dir=request.app.state.settings.state_dir,
        )
    summary = _summarize_job(job, trials)
    return EvaluationDetailResponse.model_validate({**summary, "report": report})


@evaluations_router.get(
    "/{eval_id}/export",
    responses=error_responses(404, 409, 422),
    summary="Export a completed batch evaluation report",
    description="Download JSON, CSV, Chinese CSV (csv_zh), trial CSV, or Markdown.",
)
def export_evaluation(
    eval_id: str,
    request: Request,
    fmt: Annotated[ExportFormat, Query(alias="format")] = "json",
) -> Response:
    with request.app.state.engine.connect() as conn:
        job = evaluations.get_job(conn, eval_id)
        if job is None:
            raise ApiError(404, "not_found", f"There is no evaluation job {eval_id!r}.")
        report, trials = _build_and_cache_report(
            conn,
            job_id=eval_id,
            suite=str(job["suite"]),
            baseline=job["baseline"],
            state_dir=request.app.state.settings.state_dir,
        )
    if report is None or job["status"] != "completed":
        raise ApiError(
            409,
            "conflict",
            f"Evaluation job {eval_id!r} has not completed yet and cannot be exported.",
        )
    content, media_type, filename = _render_export(
        report,
        trials,
        fmt,
        state_dir=request.app.state.settings.state_dir,
    )
    safe_name = "".join(c if c.isascii() and (c.isalnum() or c in "-_.") else "_" for c in filename)
    headers = {"Content-Disposition": f'attachment; filename="{safe_name}"'}
    if fmt == "json":
        return Response(content=content, media_type=media_type, headers=headers)
    return PlainTextResponse(content=content, media_type=media_type, headers=headers)
