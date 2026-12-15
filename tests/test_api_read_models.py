"""Database integration tests for scenario, KPI, decision, and runtime state read-model APIs."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine

import portev.persistence.models  # noqa: F401
from portev.persistence import migrate
from portev.persistence.pack import load_pack, read_pack
from tests.support.api import app_on, error_of

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"
WAIT_S = 30.0


@pytest.fixture(scope="module")
def store(new_database: Callable[[], URL]) -> Iterator[Engine]:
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


def _poll_until(
    fn: Callable[[], Any], *, predicate: Callable[[Any], bool], timeout_s: float = WAIT_S
) -> Any:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = fn()
        if predicate(last):
            return last
        time.sleep(0.03)
    raise AssertionError(f"timed out after {timeout_s}s; last value: {last!r}")


def test_scenarios_and_not_found_read_models(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=1, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        all_scenarios = client.get("/api/v1/scenarios")
        assert all_scenarios.status_code == 200
        rows = all_scenarios.json()
        assert len(rows) == 30
        assert rows[0]["scenario_id"] == "S001"
        assert rows[0]["task_count"] == 40
        assert rows[0]["vehicle_count"] == 10
        assert rows[0]["charger_count"] == 3

        stress_only = client.get("/api/v1/scenarios", params={"load_regime": "stress"})
        assert stress_only.status_code == 200
        assert len(stress_only.json()) == 10
        assert all(item["load_regime"] == "stress" for item in stress_only.json())

        detail = client.get("/api/v1/scenarios/S001")
        assert detail.status_code == 200
        body = detail.json()
        assert body["scenario_id"] == "S001"
        assert len(body["nodes"]) == 12
        assert len(body["edges"]) == 17
        assert len(body["tasks"]) == 40

        for path in (
            "/api/v1/scenarios/NO_SUCH",
            "/api/v1/runs/NO_SUCH/kpi",
            "/api/v1/runs/NO_SUCH/decisions",
            "/api/v1/runs/NO_SUCH/state",
        ):
            missing = client.get(path)
            assert missing.status_code == 404
            assert error_of(missing)["code"] == "not_found"


def test_baseline_and_live_run_kpi_decisions_and_state(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=1, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        # 1. Stored KPI table path from dataset reference baseline run
        base_kpi = client.get("/api/v1/runs/S001-BASELINE/kpi")
        assert base_kpi.status_code == 200
        base_body = base_kpi.json()
        assert base_body["source"] == "database"
        assert base_body["summary"]["task_count"] == 40
        assert len(base_body["task_results"]) == 40
        assert base_body["baseline"] is not None

        # 2. Live worker run -> advance to 480 -> verify live KPI, decisions, and runtime state
        headers = _headers(client)
        created = client.post(
            "/api/v1/runs",
            headers=headers,
            json={"scenario_id": "S001", "policy": "rolling_heuristic", "seed": 42},
        )
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        start_job = created.json()["job_id"]
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{start_job}").json(),
            predicate=lambda j: j["status"] == "completed",
        )

        adv = client.post(
            f"/api/v1/runs/{run_id}/advance",
            headers=headers,
            json={"to_min": 480.0},
        )
        assert adv.status_code == 202
        adv_job = adv.json()["job_id"]
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{adv_job}").json(),
            predicate=lambda j: j["status"] == "completed",
        )

        kpi_resp = client.get(f"/api/v1/runs/{run_id}/kpi")
        assert kpi_resp.status_code == 200
        kpi = kpi_resp.json()
        assert kpi["source"] == "live_events"
        assert kpi["summary"]["task_count"] == 40
        assert kpi["summary"]["completed_tasks"] >= 35
        assert kpi["summary"]["reserve_violations"] == 0
        assert kpi["baseline"] is not None
        assert len(kpi["event_refs"]["completed_tasks"]) == kpi["summary"]["completed_tasks"]

        dec_resp = client.get(
            f"/api/v1/runs/{run_id}/decisions",
            params={"offset": 0, "limit": 10, "order": "desc"},
        )
        assert dec_resp.status_code == 200
        dec = dec_resp.json()
        assert dec["total"] > 0
        assert 1 <= len(dec["items"]) <= 10
        assert dec["items"][0]["rationale"]
        assert isinstance(dec["items"][0]["candidates"], list)

        first_vid = dec["items"][0]["vehicle_id"]
        if first_vid is not None:
            filtered = client.get(
                f"/api/v1/runs/{run_id}/decisions",
                params={"vehicle_id": first_vid, "limit": 5},
            )
            assert filtered.status_code == 200
            assert all(it["vehicle_id"] == first_vid for it in filtered.json()["items"])

        state_resp = client.get(f"/api/v1/runs/{run_id}/state")
        assert state_resp.status_code == 200
        st = state_resp.json()
        assert len(st["vehicles"]) == 10
        assert len(st["tasks"]) == 40
        assert len(st["soc_log"]) > 0
        assert st["sim_time_min"] >= 480.0
        for res in st["reservations"]:
            assert res["end_min"] > res["start_min"]
