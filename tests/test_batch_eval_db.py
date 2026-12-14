"""PostgreSQL lease and trial persistence tests for batch evaluations."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import URL, Engine, create_engine, text

import portev.persistence.models  # noqa: F401
from portev.batch_eval import run_batch_evaluation
from portev.persistence import evaluations, migrate
from portev.persistence.evaluations import TrialKey
from portev.persistence.pack import load_pack, read_pack

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as conn:
        load_pack(conn, read_pack(DATASET))
    yield engine
    engine.dispose()


def test_evaluation_job_lease_claim_renewal_and_expired_takeover(store: Engine) -> None:
    """Leased job lifecycle supports claim, renewal, expired lease steal, and partial resume."""
    with store.begin() as conn:
        job_id = evaluations.enqueue_job(
            conn,
            suite="lease-test",
            seeds=[1, 2],
            scenario_ids=["S001", "S003"],
            policies=["fcfs_baseline", "rolling_heuristic"],
        )
        assert evaluations.get_job(conn, job_id)["status"] == "queued"  # type: ignore[index]
        assert len(evaluations.pending_trials(conn, job_id)) == 8

        claimed = evaluations.claim_job(conn, job_id=job_id, lease_seconds=60.0)
        assert claimed is not None and claimed.status == "running"
        assert evaluations.claim_job(conn, job_id=job_id, lease_seconds=60.0) is None
        assert evaluations.renew_lease(conn, job_id, lease_seconds=120.0) is True

        # Record 2 of 8 trials before simulating lease expiry.
        evaluations.record_trial(
            conn,
            job_id=job_id,
            scenario_id="S001",
            policy_id="fcfs_baseline",
            seed=1,
            metrics={"on_time_completion_rate_pct": 85.0},
            artifacts_path="/tmp/out",
        )
        evaluations.record_trial(
            conn,
            job_id=job_id,
            scenario_id="S001",
            policy_id="fcfs_baseline",
            seed=2,
            metrics={"on_time_completion_rate_pct": 87.0},
        )
        conn.execute(
            text(
                "UPDATE evaluation_job SET lease_until = now() - interval '5 seconds'"
                " WHERE job_id = :jid"
            ),
            {"jid": job_id},
        )

        # A second runner steals the expired lease and sees only the remaining 6 trials.
        stolen = evaluations.claim_job(conn, job_id=job_id, lease_seconds=60.0)
        assert stolen is not None and stolen.job_id == job_id
        remaining = evaluations.pending_trials(conn, job_id)
        assert len(remaining) == 6
        assert TrialKey("S001", "fcfs_baseline", 1) not in remaining

        evaluations.finish_job(conn, job_id, status="completed")
        done = evaluations.get_job(conn, job_id)
        assert done is not None and done["status"] == "completed" and done["lease_until"] is None
        assert evaluations.renew_lease(conn, job_id, lease_seconds=60.0) is False
        assert evaluations.get_job(conn, "EV-MISSING") is None

        for bad_kwargs in (
            {"suite": " ", "seeds": [1], "scenario_ids": ["S001"], "policies": ["fcfs_baseline"]},
            {"suite": "ok", "seeds": [], "scenario_ids": ["S001"], "policies": ["fcfs_baseline"]},
        ):
            with pytest.raises(ValueError):
                evaluations.enqueue_job(conn, **bad_kwargs)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            evaluations.claim_job(conn, lease_seconds=0.0)
        with pytest.raises(ValueError):
            evaluations.renew_lease(conn, job_id, lease_seconds=-1.0)
        with pytest.raises(ValueError):
            evaluations.finish_job(conn, job_id, status="running")


def test_batch_eval_db_mode_records_and_resumes_expired_lease(
    store: Engine, tmp_path: Path
) -> None:
    """``run_batch_evaluation(..., use_db=True)`` writes trials and resumes partial jobs."""
    db_url = store.url.render_as_string(hide_password=False)
    report = run_batch_evaluation(
        suite="db-smoke",
        scenarios_selector="S001,S003",
        policy_tokens=("fcfs_baseline", "rolling_heuristic"),
        seeds_arg="scenario",
        pack_dir=DATASET,
        out_dir=tmp_path / "full",
        workers=2,
        use_db=True,
        db_url=db_url,
    )
    job_id = report["evaluation_job_id"]
    with store.connect() as conn:
        job = evaluations.get_job(conn, job_id)
        trials = evaluations.list_trials(conn, job_id)
    assert job is not None and job["status"] == "completed"
    assert len(trials) == 4
    assert all(row["metrics"] is not None for row in trials)

    # Pre-seed an interrupted job with 1 completed trial and expired lease, then resume via CLI API.
    with store.begin() as conn:
        partial_id = evaluations.enqueue_job(
            conn,
            suite="db-resume",
            seeds=[77],
            scenario_ids=["S001", "S003"],
            policies=["fcfs_baseline", "rolling_heuristic"],
        )
        evaluations.claim_job(conn, job_id=partial_id, lease_seconds=60.0)
        evaluations.record_trial(
            conn,
            job_id=partial_id,
            scenario_id="S001",
            policy_id="fcfs_baseline",
            seed=77,
            metrics={
                "on_time_completion_rate_pct": 80.0,
                "mean_tardiness_min": 5.0,
                "p90_tardiness_min": 12.0,
                "energy_per_completed_task_kwh": 14.0,
                "reserve_violations": 0,
                "replan_latency_ms": {"p50": None, "p95": None, "max": None},
            },
        )
        conn.execute(
            text(
                "UPDATE evaluation_job SET lease_until = now() - interval '10 seconds'"
                " WHERE job_id = :jid"
            ),
            {"jid": partial_id},
        )

    resumed = run_batch_evaluation(
        suite="db-resume",
        scenarios_selector="S001,S003",
        policy_tokens=("fcfs_baseline", "rolling_heuristic"),
        seeds_arg="77",
        pack_dir=DATASET,
        out_dir=tmp_path / "resumed",
        workers=1,
        db_url=db_url,
        resume_job_id=partial_id,
    )
    assert resumed["evaluation_job_id"] == partial_id
    with store.connect() as conn:
        resumed_job = evaluations.get_job(conn, partial_id)
        resumed_trials = evaluations.list_trials(conn, partial_id)
    assert resumed_job is not None and resumed_job["status"] == "completed"
    assert len(resumed_trials) == 4 and all(r["metrics"] is not None for r in resumed_trials)

    # Missing resume_job_id raises RuntimeError; mid-run worker exception marks job failed.
    with pytest.raises(RuntimeError, match="could not be claimed"):
        run_batch_evaluation(
            scenarios_selector="S001",
            policy_tokens=("fcfs_baseline",),
            pack_dir=DATASET,
            db_url=db_url,
            resume_job_id="EV-DOES-NOT-EXIST",
        )

    def _boom(*_args: object, **_kwargs: object) -> list[object]:
        raise RuntimeError("boom")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("portev.batch_eval.cli.execute_trials", _boom)
    with pytest.raises(RuntimeError, match="boom"):
        run_batch_evaluation(
            suite="fail-test",
            scenarios_selector="S001",
            policy_tokens=("fcfs_baseline",),
            pack_dir=DATASET,
            use_db=True,
            db_url=db_url,
        )
    monkeypatch.undo()
