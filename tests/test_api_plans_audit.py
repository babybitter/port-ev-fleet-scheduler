"""Database integration tests for run plans approval, revision conflicts, and audit trail."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import URL, Engine, create_engine, insert

import portev.persistence.models  # noqa: F401
from portev.persistence import migrate
from portev.persistence.decision import Plan
from portev.persistence.pack import load_pack, read_pack
from tests.support.api import app_on, error_of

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


def _dsn(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _headers(client: TestClient) -> dict[str, str]:
    opened = client.post("/api/v1/session", json={})
    assert opened.status_code == 200
    return {"x-csrf-token": opened.json()["csrf_token"]}


def _poll_until(
    fn: Callable[[], Any], *, predicate: Callable[[Any], bool], timeout_s: float = 30.0
) -> Any:
    deadline = time.monotonic() + timeout_s
    last = None
    while time.monotonic() < deadline:
        last = fn()
        if predicate(last):
            return last
        time.sleep(0.03)
    raise AssertionError(f"timed out after {timeout_s}s; last value: {last!r}")


def test_plan_approval_modification_rejection_conflicts_and_audit(store: Engine) -> None:
    app = app_on(_dsn(store), max_workers=1, job_poll_interval_s=0.05)
    with TestClient(app) as client:
        headers = _headers(client)

        # 404 checks on unknown run
        for path in ("/api/v1/runs/NO_SUCH/plans", "/api/v1/runs/NO_SUCH/audit"):
            missing = client.get(path)
            assert missing.status_code == 404
            assert error_of(missing)["code"] == "not_found"
        missing_dec = client.post(
            "/api/v1/runs/NO_SUCH/plans/P1/decision",
            headers=headers,
            json={"action": "approve", "expected_revision": 0},
        )
        assert missing_dec.status_code == 404

        # Create and start a real S001 run
        created = client.post(
            "/api/v1/runs",
            headers=headers,
            json={"scenario_id": "S001", "policy": "rolling_heuristic", "seed": 42},
        )
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{created.json()['job_id']}").json(),
            predicate=lambda j: j["status"] == "completed",
        )

        # Advance one decision point so worker inserts real Plan & DispatchDecision rows
        adv = client.post(f"/api/v1/runs/{run_id}/advance", headers=headers, json={})
        assert adv.status_code == 202
        _poll_until(
            lambda: client.get(f"/api/v1/jobs/{adv.json()['job_id']}").json(),
            predicate=lambda j: j["status"] == "completed",
        )

        plans_resp = client.get(f"/api/v1/runs/{run_id}/plans")
        assert plans_resp.status_code == 200
        plans_data = plans_resp.json()
        assert plans_data["run_id"] == run_id
        assert len(plans_data["items"]) >= 1
        first_plan = plans_data["items"][0]
        plan_id = first_plan["plan_id"]

        # Validation: reject without reason -> 422; modify without modifications -> 422
        bad_reject = client.post(
            f"/api/v1/runs/{run_id}/plans/{plan_id}/decision",
            headers=headers,
            json={"action": "reject", "expected_revision": 0, "reason": "   "},
        )
        assert bad_reject.status_code == 422
        bad_mod = client.post(
            f"/api/v1/runs/{run_id}/plans/{plan_id}/decision",
            headers=headers,
            json={"action": "modify", "expected_revision": 0},
        )
        assert bad_mod.status_code == 422

        # Create a real reviewable `proposed` plan via POST /runs/{run_id}/plans
        proposed = client.post(f"/api/v1/runs/{run_id}/plans", headers=headers, json={})
        assert proposed.status_code == 201
        proposed_body = proposed.json()
        assert proposed_body["status"] == "proposed"
        proposed_plan_id = proposed_body["plan_id"]
        proposed_rev = proposed_body["base_revision"]

        # Stale expected_revision -> 409 conflict
        stale = client.post(
            f"/api/v1/runs/{run_id}/plans/{proposed_plan_id}/decision",
            headers=headers,
            json={"action": "approve", "expected_revision": 99},
        )
        assert stale.status_code == 409
        assert error_of(stale)["code"] == "conflict"

        # Approve the proposed plan directly -> updates status to approved, increments run revision
        approved = client.post(
            f"/api/v1/runs/{run_id}/plans/{proposed_plan_id}/decision",
            headers=headers,
            json={
                "action": "approve",
                "expected_revision": proposed_rev,
                "reason": "Looks optimal",
            },
        )
        assert approved.status_code == 200
        app_body = approved.json()
        assert app_body["plan_status"] == "approved"
        assert app_body["revision"] == proposed_rev + 1
        assert app_body["action"] == "approve"

        # Re-deciding already-approved plan -> 409 conflict
        again = client.post(
            f"/api/v1/runs/{run_id}/plans/{proposed_plan_id}/decision",
            headers=headers,
            json={"action": "approve", "expected_revision": proposed_rev + 1},
        )
        assert again.status_code == 409

        # Also test rejecting a second proposed plan at rev+1
        with store.begin() as conn:
            conn.execute(
                insert(Plan).values(
                    plan_id=f"{run_id}:P9002",
                    run_id=run_id,
                    plan_version=9002,
                    base_revision=proposed_rev + 1,
                    policy_id="rolling_heuristic",
                    status="proposed",
                    objective_value=11.0,
                    kpi_predicted=None,
                )
            )

        # 2. Reject P9002 with reason -> persists user_action with reason
        rejected = client.post(
            f"/api/v1/runs/{run_id}/plans/{run_id}:P9002/decision",
            headers=headers,
            json={
                "action": "reject",
                "expected_revision": proposed_rev + 1,
                "reason": "Reserve margin too tight on V03",
            },
        )
        assert rejected.status_code == 200
        assert rejected.json()["plan_status"] == "rejected"
        assert rejected.json()["revision"] == proposed_rev + 2

        # Verify unified audit trail contains both user_actions
        audit_resp = client.get(f"/api/v1/runs/{run_id}/audit")
        assert audit_resp.status_code == 200
        audit = audit_resp.json()
        assert len(audit["user_actions"]) >= 2
        actions_by_type = {ua["action"]: ua for ua in audit["user_actions"]}
        assert "approve" in actions_by_type
        assert "reject" in actions_by_type
        assert actions_by_type["reject"]["reason"] == "Reserve margin too tight on V03"

        # Send a disturbance command with stale revision so audit captures rejected command too
        cmd_resp = client.post(
            f"/api/v1/runs/{run_id}/commands",
            headers=headers,
            json={
                "command_id": f"CMD-STALE-{run_id}",
                "expected_revision": 999,
                "action": "disturbance.inject",
                "args": {
                    "event_id": "D1",
                    "event_type": "charger_outage",
                    "start_min": 100,
                    "duration_min": 30,
                    "target_id": "C01",
                    "magnitude": 1,
                    "unit": "charger_count",
                },
            },
        )
        assert cmd_resp.status_code == 201
        assert cmd_resp.json()["status"] == "rejected"

        audit_after = client.get(f"/api/v1/runs/{run_id}/audit").json()
        assert any(c["status"] == "rejected" for c in audit_after["commands"])
