"""End-to-end database integration tests for /api/v1/evaluations routes."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, delete, select
from sqlalchemy.dialects.postgresql import insert as upsert

import portev.persistence.models  # noqa: F401
from portev.batch_eval import run_batch_evaluation
from portev.persistence import evaluations, migrate
from portev.persistence.evaluation import EvaluationJob, EvaluationTrial
from portev.persistence.evaluations import TrialKey
from portev.persistence.master_data import Scenario as ScenarioRow
from portev.persistence.pack import load_pack, read_pack
from tests.support.api import app_on, error_of

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
WAIT_S = 45.0


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
    """Migrated database loaded once with the workspace scenario pack."""
    engine = create_engine(new_database())
    migrate.upgrade(engine)
    with engine.begin() as conn:
        load_pack(conn, read_pack(DATASET))
    yield engine
    engine.dispose()


def _dsn(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _headers(client: TestClient) -> dict[str, str]:
    opened = client.post("/api/v1/session", json={})
    assert opened.status_code == 200
    return {"x-csrf-token": opened.json()["csrf_token"]}


def _wait_eval(client: TestClient, eval_id: str, *, timeout_s: float = WAIT_S) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/evaluations/{eval_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("completed", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"evaluation {eval_id} timed out; last={last!r}")


def test_evaluations_api_matches_cli_and_exports_all_formats(store: Engine, tmp_path: Path) -> None:
    """API evaluation report matches CLI build_report metric-for-metric and exports JSON/CSV/MD."""
    app = app_on(_dsn(store))
    with TestClient(app) as client:
        headers = _headers(client)

        # Unauthenticated create is rejected with 403 (CSRF / session required).
        unauth = client.post(
            "/api/v1/evaluations",
            json={"scenario_ids": ["S001"], "policies": ["fcfs_baseline"]},
        )
        assert unauth.status_code == 403

        # Unknown policy -> 422; unknown scenario -> 404.
        bad_pol = client.post(
            "/api/v1/evaluations",
            json={"scenario_ids": ["S001"], "policies": ["no_such_policy"]},
            headers=headers,
        )
        assert bad_pol.status_code == 422
        assert error_of(bad_pol)["code"] == "validation_error"

        bad_sc = client.post(
            "/api/v1/evaluations",
            json={"scenario_ids": ["S-NOPE"], "policies": ["fcfs_baseline"]},
            headers=headers,
        )
        assert bad_sc.status_code == 404

        # Launch real async evaluation on S001 + S003 (normal + peak) with 2 policies.
        created = client.post(
            "/api/v1/evaluations",
            json={
                "suite": "api-parity",
                "scenario_ids": ["S001", "S003"],
                "policies": ["fcfs_baseline", "rolling_heuristic"],
                "baseline": "fcfs_baseline",
                "workers": 1,
            },
            headers=headers,
        )
        assert created.status_code == 202
        accepted = created.json()
        assert accepted["status"] == "queued"
        assert accepted["total_trials"] == 4
        eval_id = accepted["job_id"]

        detail = _wait_eval(client, eval_id)
        assert detail["status"] == "completed"
        assert detail["progress"]["completed_trials"] == 4
        assert detail["progress"]["progress_pct"] == 100.0
        assert detail["lease_until"] is None
        assert detail["report"] is not None

        # Run the exact same evaluation via the CLI and assert metric-for-metric parity.
        cli_report = run_batch_evaluation(
            suite="api-parity",
            scenarios_selector="S001,S003",
            policy_tokens=("fcfs_baseline", "rolling_heuristic"),
            baseline="fcfs_baseline",
            seeds_arg="scenario",
            pack_dir=DATASET,
            workers=1,
        )
        for group in ("all", "normal", "peak", "stress"):
            if group in ("all", "normal"):
                for pol in ("fcfs_baseline", "rolling_heuristic"):
                    assert detail["report"]["groups"][group]["metrics"][pol] == pytest.approx(
                        cli_report["groups"][group]["metrics"][pol], abs=1e-6
                    )
            else:
                assert (
                    detail["report"]["groups"][group]["metrics"]
                    == cli_report["groups"][group]["metrics"]
                )
        pair_key = "rolling_heuristic-vs-fcfs_baseline"
        for metric, api_entry in detail["report"]["paired_delta"][pair_key].items():
            if metric in ("by_group", "unfavorable"):
                assert api_entry == cli_report["paired_delta"][pair_key][metric]
            else:
                assert api_entry == pytest.approx(
                    cli_report["paired_delta"][pair_key][metric], abs=1e-6
                )

        # List includes the completed job.
        listed = client.get("/api/v1/evaluations?limit=10")
        assert listed.status_code == 200
        assert any(item["job_id"] == eval_id for item in listed.json())

        # Export in all 4 formats.
        for fmt, expected_ct in (
            ("json", "application/json"),
            ("csv", "text/csv"),
            ("csv_zh", "text/csv"),
            ("trials_csv", "text/csv"),
            ("markdown", "text/markdown"),
        ):
            exp = client.get(f"/api/v1/evaluations/{eval_id}/export?format={fmt}")
            assert exp.status_code == 200
            assert expected_ct in exp.headers["content-type"]
            assert "attachment;" in exp.headers["content-disposition"]
            assert len(exp.text) > 20
            if fmt == "csv_zh":
                assert exp.content.startswith(b"\xef\xbb\xbf")
                assert all(word in exp.text for word in ["对照组", "实验组", "百分点", "配对差值"])
            elif fmt == "csv":
                assert exp.text.startswith("section,group,policy_or_pair,metric,")

        # Missing job -> 404 on detail & export.
        assert client.get("/api/v1/evaluations/EV-MISSING").status_code == 404
        assert client.get("/api/v1/evaluations/EV-MISSING/export?format=json").status_code == 404


def test_evaluations_pending_conflict_and_multi_pack_fallback(
    store: Engine, tmp_path: Path
) -> None:
    """Queued job with incomplete trials returns 409 on export and rebuilds report when filled."""
    app = app_on(_dsn(store))
    with TestClient(app) as client:
        with store.begin() as conn:
            job_id = evaluations.enqueue_job(
                conn,
                suite="pending-check",
                seeds=[42],
                scenario_ids=["S001", "S003"],
                policies=["fcfs_baseline"],
                trials=[
                    TrialKey("S001", "fcfs_baseline", 42),
                    TrialKey("S003", "fcfs_baseline", 42),
                ],
            )
            # Mark one completed with metrics and leave the other pending.
            evaluations.record_trial(
                conn,
                job_id=job_id,
                scenario_id="S001",
                policy_id="fcfs_baseline",
                seed=42,
                metrics={"on_time_completion_rate_pct": 80.0},
            )

        detail = client.get(f"/api/v1/evaluations/{job_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["progress"]["completed_trials"] == 1
        assert body["progress"]["progress_pct"] == 50.0
        assert body["report"] is None

        # Exporting an incomplete job returns 409 conflict.
        exp_pending = client.get(f"/api/v1/evaluations/{job_id}/export?format=json")
        assert exp_pending.status_code == 409

        # Complete remaining trial without cached report.json so report rebuilds from DB.
        with store.begin() as conn:
            evaluations.record_trial(
                conn,
                job_id=job_id,
                scenario_id="S003",
                policy_id="fcfs_baseline",
                seed=42,
                metrics={"on_time_completion_rate_pct": 90.0},
            )
            evaluations.finish_job(conn, job_id, status="completed")
        rebuilt = client.get(f"/api/v1/evaluations/{job_id}")
        assert rebuilt.status_code == 200
        assert rebuilt.json()["report"] is not None

        # Verify _fingerprint_inputs_from_db handles multi-pack scenarios cleanly.
        from portev.api.evaluations import _fingerprint_inputs_from_db

        with store.begin() as conn:
            conn.execute(
                upsert(ScenarioRow)
                .values(
                    scenario_id="S-ALT-PACK",
                    seed=1,
                    load_regime="normal",
                    shift_length_min=480.0,
                    release_profile="normal",
                    generation_version="1.0",
                    source_kind="manual",
                    pack_hash="a" * 64,
                )
                .on_conflict_do_nothing()
            )
            fp = _fingerprint_inputs_from_db(conn, ["S001", "S-ALT-PACK"])
            assert len(fp) == 64
            # Also exercise replace_pending_trials helper cleanly.
            evaluations.replace_pending_trials(
                conn,
                job_id,
                seeds=[7],
                trials=[TrialKey("S001", "fcfs_baseline", 7)],
            )
        with store.connect() as conn:
            job = conn.execute(
                select(EvaluationJob).where(EvaluationJob.job_id == job_id)
            ).mappings()
            assert job.first() is not None
            trials = conn.execute(
                select(EvaluationTrial).where(EvaluationTrial.job_id == job_id)
            ).all()
            assert len(trials) == 1
            # Clean up synthetic scenario row.
            conn.execute(delete(EvaluationTrial).where(EvaluationTrial.job_id == job_id))
            conn.execute(delete(EvaluationJob).where(EvaluationJob.job_id == job_id))
            conn.execute(delete(ScenarioRow).where(ScenarioRow.scenario_id == "S-ALT-PACK"))
        assert tmp_path.exists()


def test_selected_baseline_survives_rebuilding_the_report(store: Engine) -> None:
    with TestClient(app_on(_dsn(store))) as client:
        headers = _headers(client)
        payload = {
            "scenario_ids": ["S001"],
            "policies": ["fcfs_baseline", "rolling_heuristic"],
            "baseline": "rolling_heuristic",
            "workers": 1,
        }
        url = "/api/v1/evaluations"
        assert (
            client.post(url, json={**payload, "baseline": "absent"}, headers=headers).status_code
            == 422
        )
        job = client.post(url, json=payload, headers=headers).json()["job_id"]
        detail = _wait_eval(client, job)
        assert detail["report"]["baseline"] == "rolling_heuristic"
        assert "fcfs_baseline-vs-rolling_heuristic" in detail["report"]["paired_delta"]
        assert detail["report"]["job_id"] == job
