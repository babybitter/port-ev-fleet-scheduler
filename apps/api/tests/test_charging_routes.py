"""Tests for charging REST routes: /algorithms, /optimize, /jobs/{job_id}, /validate."""

from __future__ import annotations

import gc
import json
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

from fastapi.testclient import TestClient

from portev.api.security import COOKIE_NAME
from portev.charging import (
    ChargingRegistry,
    HeuristicChargingOptimizer,
    MilpPulpChargingOptimizer,
    conformance_scenarios,
)
from portev.contracts import ChargingPlan, ChargingProblem
from tests.support.api import error_of, make_app

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE_PROBLEM = ROOT / "contracts" / "examples" / "charging-problem.v1.json"


def _auth_headers(client: TestClient) -> dict[str, str]:
    opened = client.post("/api/v1/session", json={})
    assert opened.status_code == 200
    assert COOKIE_NAME in client.cookies
    return {"x-csrf-token": opened.json()["csrf_token"]}


class _SlowHangingPlugin(HeuristicChargingOptimizer):
    """Plugin intentionally sleeping longer than the budget to verify timeout handling."""

    name = "heuristic"
    finished = threading.Event()
    version = "0.0.1-slow"
    options_schema: ClassVar[dict[str, Any]] = {"type": "object", "additionalProperties": False}

    def solve(self, problem: ChargingProblem, options: Any, *, deadline_ts: float) -> ChargingPlan:
        time.sleep(0.35)
        self.finished.set()
        return super().solve(problem, options, deadline_ts=deadline_ts)


def test_algorithms_lists_registered_plugins_and_requires_session_for_writes() -> None:
    app = make_app()
    with TestClient(app) as client:
        res = client.get("/api/v1/charging/algorithms")
        assert res.status_code == 200
        body = res.json()
        assert body["default_algorithm"] == "auto"
        assert body["fallback_chain"] == ["milp_pulp", "cpsat", "heuristic"]
        names = {item["name"]: item for item in body["algorithms"]}
        assert {"heuristic", "milp_pulp"} <= set(names)
        assert "options_schema" in names["milp_pulp"]
        assert "tariff" in names["milp_pulp"]["capabilities"]

        prob = json.loads(EXAMPLE_PROBLEM.read_text(encoding="utf-8"))
        unauth = client.post("/api/v1/charging/optimize", json=prob)
        assert unauth.status_code == 401
        assert error_of(unauth)["code"] == "session_required"


def test_optimize_sync_explicit_algorithm_di_and_validate_route() -> None:
    app = make_app(charging_algorithm="heuristic")
    prob = json.loads(EXAMPLE_PROBLEM.read_text(encoding="utf-8"))

    with TestClient(app) as client:
        headers = _auth_headers(client)

        # Uses app.state.charging_algorithm ("heuristic") when body.options.algorithm == "auto".
        res_di = client.post("/api/v1/charging/optimize", json=prob, headers=headers)
        assert res_di.status_code == 200
        plan_di = res_di.json()
        assert plan_di["status"] == "feasible"
        assert plan_di["algorithm"]["name"] == "heuristic"
        assert plan_di["metrics"]["reserve_violations"] == 0

        # Explicit override selects milp_pulp cleanly.
        prob_milp = dict(prob, options={**prob["options"], "algorithm": "milp_pulp"})
        res_milp = client.post("/api/v1/charging/optimize", json=prob_milp, headers=headers)
        assert res_milp.status_code == 200
        plan_milp = res_milp.json()
        assert plan_milp["algorithm"]["name"] == "milp_pulp"
        assert plan_milp["metrics"]["energy_cost"] == 41.82

        # /validate accepts the valid plan and rejects a tampered plan exceeding site capacity.
        valid_res = client.post(
            "/api/v1/charging/validate",
            json={"problem": prob, "plan": plan_milp},
            headers=headers,
        )
        assert valid_res.status_code == 200
        assert valid_res.json()["valid"] is True
        assert valid_res.json()["violations"] == []

        tampered = dict(plan_milp)
        tampered["sessions"] = [
            {
                **plan_milp["sessions"][0],
                "charger_id": "S003-C03",  # out_of_service!
            }
        ]
        bad_res = client.post(
            "/api/v1/charging/validate",
            json={"problem": prob, "plan": tampered},
            headers=headers,
        )
        assert bad_res.status_code == 200
        assert bad_res.json()["valid"] is False
        assert any("out_of_service" in v for v in bad_res.json()["violations"])

        # Unknown algorithm or invalid plugin options fails fast with 422.
        prob_bad_opts = dict(
            prob,
            options={
                **prob["options"],
                "algorithm": "heuristic",
                "plugin_options": {"not_a_real_option": True},
            },
        )
        err_res = client.post("/api/v1/charging/optimize", json=prob_bad_opts, headers=headers)
        assert err_res.status_code == 422
        assert error_of(err_res)["code"] == "validation_error"


def test_optimize_timeout_returns_timeout_status_without_hanging() -> None:
    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(_SlowHangingPlugin)

    app = make_app(charging_algorithm="heuristic")
    app.state.charging_registry = reg

    prob = conformance_scenarios()["standard"].model_dump(mode="json")
    prob["options"] = {**prob["options"], "algorithm": "heuristic", "time_limit_ms": 60}

    with TestClient(app) as client:
        headers = _auth_headers(client)
        # Reclaim cyclic garbage from previous suites before the timed request.
        # Leave GC enabled and measure the complete HTTP round trip, including dispatch.
        gc.collect()
        _SlowHangingPlugin.finished.clear()
        started = time.perf_counter()
        res = client.post("/api/v1/charging/optimize", json=prob, headers=headers)
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        assert res.status_code == 200
        assert res.json()["status"] == "timeout"
        # Strictly shorter than the plugin's 350ms sleep while allowing OS thread-pool jitter.
        assert elapsed_ms < 345.0
        assert not _SlowHangingPlugin.finished.is_set()


def test_optimize_async_202_mode_and_job_polling() -> None:
    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(HeuristicChargingOptimizer)
    reg.register(MilpPulpChargingOptimizer)

    # Low sync threshold (500ms) forces high-budget calls into 202 async mode automatically.
    app = make_app(charging_sync_limit_ms=500, charging_async_workers=2)
    app.state.charging_registry = reg
    prob = conformance_scenarios()["standard"].model_dump(mode="json")
    prob["options"] = {**prob["options"], "algorithm": "auto", "time_limit_ms": 1500}

    with TestClient(app) as client:
        headers = _auth_headers(client)
        # Missing job returns 404.
        missing = client.get("/api/v1/charging/jobs/CHG-missing")
        assert missing.status_code == 404

        # Threshold exceeded triggers 202 Accepted.
        acc = client.post("/api/v1/charging/optimize", json=prob, headers=headers)
        assert acc.status_code == 202
        job_id = acc.json()["job_id"]
        assert acc.json()["status"] == "queued"

        # Poll to completion.
        deadline = time.monotonic() + 5.0
        final: dict[str, Any] = {}
        while time.monotonic() < deadline:
            polled = client.get(f"/api/v1/charging/jobs/{job_id}")
            assert polled.status_code == 200
            final = polled.json()
            if final["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        assert final["status"] == "completed"
        assert final["plan"]["status"] in {"optimal", "feasible"}
        assert final["plan"]["metrics"]["reserve_violations"] == 0

        # Explicit ?async_mode=true also works even for short budgets.
        prob_short = dict(prob, options={**prob["options"], "time_limit_ms": 300})
        acc2 = client.post(
            "/api/v1/charging/optimize?async_mode=true",
            json=prob_short,
            headers=headers,
        )
        assert acc2.status_code == 202
        job_id2 = acc2.json()["job_id"]
        deadline2 = time.monotonic() + 5.0
        final2: dict[str, Any] = {}
        while time.monotonic() < deadline2:
            polled2 = client.get(f"/api/v1/charging/jobs/{job_id2}")
            assert polled2.status_code == 200
            final2 = polled2.json()
            if final2["status"] == "completed":
                break
            time.sleep(0.02)
        assert final2["status"] == "completed"
        _auth_headers(client)
        assert client.get(f"/api/v1/charging/jobs/{job_id2}").status_code == 404


class _InvalidResultPlugin(HeuristicChargingOptimizer):
    """Plugin emitting an unsafe plan to verify /optimize blocks invalid output with 422."""

    name = "heuristic"
    version = "0.0.1-invalid"
    options_schema: ClassVar[dict[str, Any]] = {"type": "object", "additionalProperties": False}

    def solve(self, problem: ChargingProblem, options: Any, *, deadline_ts: float) -> ChargingPlan:
        plan = super().solve(problem, options, deadline_ts=deadline_ts)
        return plan.model_copy(
            update={"sessions": [plan.sessions[0].model_copy(update={"charger_id": "NO_SUCH"})]}
        )


def test_single_request_can_recover_without_masking_comparison_failure() -> None:
    from portev.charging import CpsatChargingOptimizer

    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(_InvalidResultPlugin)
    reg.register(CpsatChargingOptimizer)
    app = make_app(charging_algorithm="heuristic")
    app.state.charging_registry = reg
    prob = conformance_scenarios()["standard"].model_dump(mode="json")
    prob["options"].update(algorithm="heuristic", time_limit_ms=1500)
    with TestClient(app) as client:
        headers = _auth_headers(client)
        url = "/api/v1/charging/optimize"
        assert client.post(url, json=prob, headers=headers).status_code == 422
        result = client.post(url, json=prob, headers={**headers, "X-Charging-Fallback": "1"})
        assert result.status_code == 200
        assert result.json()["status"] == "fallback"
        assert result.json()["algorithm"]["name"] == "cpsat"
        assert result.json()["algorithm"]["fallback_from"] == "heuristic"


def test_optimize_blocks_invalid_plan_and_records_failed_async_job() -> None:
    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(_InvalidResultPlugin)
    app = make_app(charging_algorithm="heuristic")
    app.state.charging_registry = reg
    prob = conformance_scenarios()["standard"].model_dump(mode="json")
    prob["options"] = {**prob["options"], "algorithm": "heuristic", "time_limit_ms": 1500}

    with TestClient(app) as client:
        headers = _auth_headers(client)
        bad_sync = client.post("/api/v1/charging/optimize", json=prob, headers=headers)
        assert bad_sync.status_code == 422
        assert error_of(bad_sync)["code"] == "validation_error"

        bad_async = client.post(
            "/api/v1/charging/optimize?async_mode=true", json=prob, headers=headers
        )
        assert bad_async.status_code == 202
        job_id = bad_async.json()["job_id"]
        deadline = time.monotonic() + 5.0
        job_state: dict[str, Any] = {}
        while time.monotonic() < deadline:
            polled = client.get(f"/api/v1/charging/jobs/{job_id}")
            assert polled.status_code == 200
            job_state = polled.json()
            if job_state["status"] == "failed":
                break
            time.sleep(0.02)
        assert job_state["status"] == "failed"
        assert job_state["error"]["field"] == "optimize"

        # Unknown algorithm returns 422 before submitting (using an isolated empty registry
        # so this test stays valid as additional built-in plugins such as cpsat are added).
        app.state.charging_registry = ChargingRegistry(discover_entry_points=False)
        prob_unknown = dict(prob, options={**prob["options"], "algorithm": "cpsat"})
        unknown_res = client.post("/api/v1/charging/optimize", json=prob_unknown, headers=headers)
        assert unknown_res.status_code == 422
        assert error_of(unknown_res)["code"] == "validation_error"


def test_exception_is_distinct_from_timeout_and_session_scope_is_enforced() -> None:
    class Broken(HeuristicChargingOptimizer):
        def solve(self, problem, options, *, deadline_ts):
            raise RuntimeError("failed")

    app = make_app(charging_algorithm="heuristic", session_cookie="isolated_charge")
    reg = ChargingRegistry(discover_entry_points=False)
    reg.register(Broken)
    app.state.charging_registry = reg
    body = conformance_scenarios()["standard"].model_dump(mode="json")
    body["options"].update(algorithm="heuristic", time_limit_ms=1000)
    with TestClient(app) as client:
        response = client.post("/api/v1/session", json={})
        assert "isolated_charge" in client.cookies and COOKIE_NAME not in client.cookies
        headers = {"x-csrf-token": response.json()["csrf_token"]}
        url = "/api/v1/charging/optimize"
        assert client.post(url, json=body, headers=headers).status_code == 422
        fallback = client.post(url, json=body, headers={**headers, "X-Charging-Fallback": "1"})
        assert fallback.json()["status"] == "error"
        assert "RuntimeError" in fallback.json()["warnings"][0]
        assert (
            client.post(url, json=body, headers={**headers, "X-Charging-Fallback": "x"}).status_code
            == 422
        )
        assert client.delete("/api/v1/session", headers=headers).status_code == 204
        assert "isolated_charge" not in client.cookies
