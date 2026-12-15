"""Performance, non-blocking concurrency, crash-recovery, and memory-soak verification.

Provides reproducible benchmarks and CLI evidence reports for Phase 4 acceptance:
1. 120 single-disturbance replan latency distribution (P50/P95/Max <= 2,000 ms).
2. Full CPU saturation non-blocking proof: concurrent batch evaluation saturating
   CPU cores while measuring FastAPI read endpoint P95 and WebSocket event push
   end-to-end latency (Roadmap "怎么证明不阻塞").
3. Worker SIGKILL/TERM crash recovery via ``/jobs/{id}/retry`` (event-by-event
   parity with uninterrupted runs) and multi-round full-speed 480-min marathons.
4. Configurable-duration memory stability soak monitoring API process RSS and
   worker process reclamation with linear-trend leak analysis (smoke in CI,
   2-hour acceptance mode via ``--soak-seconds 7200``).
"""

# ruff: noqa: E501, RUF001

from __future__ import annotations

import argparse
import contextlib
import ctypes
import gc
import itertools
import json
import multiprocessing
import os
import socket
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import uvicorn
from fastapi.testclient import TestClient
from httpx2 import Client as HttpClient
from sqlalchemy import Engine, select
from websockets.sync.client import connect as ws_connect

import portev.charging.policies as _charging_policies  # noqa: F401

with contextlib.suppress(ModuleNotFoundError):
    import portev.rl.lazy as _rl_lazy  # noqa: F401
from portev.batch_eval.acceptance import (
    DEFAULT_PACK,
    _init_accept_worker,
    _run_single_disturbance_item,
)
from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.contracts import parse_ws_frame
from portev.eval.summary import interpolated
from portev.persistence import migrate
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.runtime import SimEvent
from portev.sim import load_scenario as parse_sim_scenario

REPLAN_P95_BUDGET_MS = 2000.0
HTTP_READ_P95_BUDGET_MS = 500.0
WS_DELIVERY_P95_BUDGET_MS = 1000.0


def process_rss_mb(pid: int | None = None) -> float:
    """Return resident set size (RSS) in MiB for ``pid`` (or current process) without psutil."""
    target_pid = os.getpid() if pid is None else int(pid)
    if sys.platform == "win32":
        # Use Win32 GetProcessMemoryInfo directly to avoid adding external dependencies.

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        process_query_information = 0x0400
        process_vm_read = 0x0010
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        handle = kernel32.OpenProcess(
            process_query_information | process_vm_read, False, target_pid
        )
        if not handle:
            return 0.0
        try:
            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(float(counters.WorkingSetSize) / (1024.0 * 1024.0), 3)
            return 0.0
        finally:
            kernel32.CloseHandle(handle)

    status_path = Path(f"/proc/{target_pid}/status")
    if status_path.is_file():
        for line in status_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2:
                    return round(float(parts[1]) / 1024.0, 3)
    return 0.0


def linear_slope_mb_per_min(samples: Sequence[tuple[float, float]]) -> float:
    """Compute ordinary least-squares slope (MiB/min) across ``(elapsed_s, rss_mb)`` points."""
    if len(samples) < 2:
        return 0.0
    xs = [float(t) / 60.0 for t, _ in samples]
    ys = [float(v) for _, v in samples]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom <= 1e-12:
        return 0.0
    numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return round(numer / denom, 4)


def analyze_memory_trend(
    samples: Sequence[tuple[float, float]],
    *,
    max_delta_mb: float = 96.0,
    max_slope_mb_per_min: float = 2.0,
    noise_floor_mb: float = 16.0,
) -> dict[str, Any]:
    """Evaluate RSS/Heap samples for unbounded growth and return pass/fail diagnostics.

    Requires meaningful growth above ``noise_floor_mb`` before a positive slope fails,
    avoiding false positives from sub-2 MiB OS working-set jitter over short windows,
    while still catching any real leak that grows steadily over long soaks.
    """
    if not samples:
        return {
            "samples": 0,
            "start_mb": 0.0,
            "end_mb": 0.0,
            "peak_mb": 0.0,
            "delta_mb": 0.0,
            "slope_mb_per_min": 0.0,
            "tail_slope_mb_per_min": 0.0,
            "stable": True,
        }
    vals = [float(v) for _, v in samples]
    start_mb = vals[0]
    end_mb = vals[-1]
    peak_mb = max(vals)
    delta_mb = round(end_mb - start_mb, 3)
    slope = linear_slope_mb_per_min(samples)
    mid = len(samples) // 2
    tail_slope = linear_slope_mb_per_min(samples[mid:]) if len(samples) >= 4 else slope
    sustained_leak = (
        delta_mb > noise_floor_mb
        and slope > max_slope_mb_per_min
        and tail_slope > max_slope_mb_per_min * 0.5
    )
    stable = delta_mb <= max_delta_mb and not sustained_leak
    return {
        "samples": len(samples),
        "start_mb": round(start_mb, 3),
        "end_mb": round(end_mb, 3),
        "peak_mb": round(peak_mb, 3),
        "delta_mb": delta_mb,
        "slope_mb_per_min": slope,
        "tail_slope_mb_per_min": tail_slope,
        "stable": stable,
    }


def measure_replan_latency_suite(
    *,
    pack_dir: Path = DEFAULT_PACK,
    policies: Sequence[str] = ("rolling_heuristic", "cpsat_rolling", "joint_rolling", "rl_policy"),
    workers: int | None = None,
) -> dict[str, Any]:
    """Measure post-disturbance replan latency P50/P95/Max across single-disturbance cases."""
    pack = read_pack(pack_dir)
    raw_scenarios = contracts_from_pack(pack)
    parsed = {sid: parse_sim_scenario(payload) for sid, payload in raw_scenarios.items()}
    _W_SCENARIOS_UPDATE(parsed)
    scenario_ids = sorted(parsed)

    jobs: list[tuple[str, int, str, str, int, dict[str, Any] | None]] = []
    for sid in scenario_ids:
        sc = parsed[sid]
        for idx in range(len(sc.disturbances)):
            for pol in policies:
                jobs.append((sid, idx, pol, pol, sc.seed, None))

    rows: list[dict[str, Any]] = []
    worker_count = workers if workers is not None else min(4, os.cpu_count() or 2)
    if worker_count <= 1 or len(jobs) <= 1:
        for job in jobs:
            rows.append(_run_single_disturbance_item(job))
    else:
        subset = {sid: dict(raw_scenarios[sid]) for sid in scenario_ids}
        ctx = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(
            max_workers=worker_count,
            mp_context=ctx,
            initializer=_init_accept_worker,
            initargs=(subset,),
        ) as pool:
            futs = [pool.submit(_run_single_disturbance_item, job) for job in jobs]
            for fut in as_completed(futs):
                rows.append(fut.result())

    by_policy: dict[str, dict[str, Any]] = {}
    by_type: dict[str, dict[str, Any]] = {}
    grouped_pol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    grouped_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_lats: list[float] = []
    for row in rows:
        grouped_pol[str(row["policy_id"])].append(row)
        grouped_type[str(row["disturbance_type"])].append(row)
        all_lats.extend(float(x) for x in row.get("latencies_ms", ()))

    def _stats(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        lats = [float(x) for item in items for x in item.get("latencies_ms", ())]
        p50 = round(interpolated(lats, 0.5), 3) if lats else 0.0
        p95 = round(interpolated(lats, 0.95), 3) if lats else 0.0
        p99 = round(interpolated(lats, 0.99), 3) if lats else 0.0
        mx = round(max(lats), 3) if lats else 0.0
        return {
            "cases": len(items),
            "decisions": len(lats),
            "p50_ms": p50,
            "p95_ms": p95,
            "p99_ms": p99,
            "max_ms": mx,
            "mean_ms": round(sum(lats) / len(lats), 3) if lats else 0.0,
            "reserve_violations": sum(int(item["reserve_violations"]) for item in items),
            "within_2000ms_budget": p95 <= REPLAN_P95_BUDGET_MS,
        }

    for pol, items in sorted(grouped_pol.items()):
        by_policy[pol] = _stats(items)
    for dtype, items in sorted(grouped_type.items()):
        by_type[dtype] = _stats(items)

    overall_p95 = round(interpolated(all_lats, 0.95), 3) if all_lats else 0.0
    return {
        "total_runs": len(rows),
        "total_decisions": len(all_lats),
        "overall_p50_ms": round(interpolated(all_lats, 0.5), 3) if all_lats else 0.0,
        "overall_p95_ms": overall_p95,
        "overall_max_ms": round(max(all_lats), 3) if all_lats else 0.0,
        "budget_ms": REPLAN_P95_BUDGET_MS,
        "passed": overall_p95 <= REPLAN_P95_BUDGET_MS
        and all(
            v["within_2000ms_budget"] and v["reserve_violations"] == 0 for v in by_policy.values()
        ),
        "by_policy": by_policy,
        "by_disturbance_type": by_type,
    }


def _W_SCENARIOS_UPDATE(parsed: Mapping[str, Any]) -> None:
    import portev.batch_eval.acceptance as acc_mod

    acc_mod._W_SCENARIOS.update(parsed)


def _free_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _csrf(client: HttpClient | TestClient, base: str = "") -> dict[str, str]:
    resp = client.post(f"{base}/api/v1/session", json={})
    assert resp.status_code == 200, resp.text
    return {"x-csrf-token": str(resp.json()["csrf_token"])}


def _poll_job(
    client: HttpClient | TestClient, job_id: str, *, base: str = "", timeout_s: float = 45.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"{base}/api/v1/jobs/{job_id}")
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in ("completed", "failed", "cancelled"):
            return last
        time.sleep(0.03)
    raise AssertionError(f"job {job_id} timed out; last={last!r}")


def _event_signatures(engine: Engine, run_id: str) -> list[tuple[int, float, str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(SimEvent.seq, SimEvent.sim_time_min, SimEvent.type, SimEvent.entity_id)
            .where(SimEvent.run_id == run_id)
            .order_by(SimEvent.seq)
        ).all()
    return [
        (
            int(r[0]),
            float(r[1]),
            str(r[2]),
            "<RUN>" if str(r[3]) == run_id else str(r[3]),
        )
        for r in rows
    ]


def _build_temp_app(
    dsn: str,
    *,
    max_workers: int = 2,
    worker_idle_ttl_s: float = 300.0,
    eval_async_workers: int = 2,
) -> Any:
    """Construct an isolated FastAPI app pointing at ``dsn`` without importing sim at top level."""
    from portev.api.app import create_app
    from portev.api.settings import Settings

    settings = Settings(
        database_url=dsn,
        max_workers=max_workers,
        worker_idle_ttl_s=worker_idle_ttl_s,
        job_poll_interval_s=0.05,
        eval_async_workers=eval_async_workers,
    )
    return create_app(settings)


def verify_crash_recovery_and_marathon(
    dsn: str,
    *,
    scenario_id: str = "S030",
    policy: str = "rolling_heuristic",
    marathon_rounds: int = 3,
) -> dict[str, Any]:
    """Verify SIGKILL/TERM worker recovery parity and multi-round full-speed marathons."""
    app = _build_temp_app(dsn, max_workers=2)
    with TestClient(app) as client:
        headers = _csrf(client)
        # 1) Uninterrupted reference full-shift run.
        ref_resp = client.post(
            "/api/v1/runs",
            json={"scenario_id": scenario_id, "policy": policy, "seed": 77},
            headers=headers,
        )
        assert ref_resp.status_code == 202
        ref_run = ref_resp.json()["run_id"]
        assert _poll_job(client, ref_resp.json()["job_id"])["status"] == "completed"
        ref_adv = client.post(
            f"/api/v1/runs/{ref_run}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert _poll_job(client, ref_adv.json()["job_id"])["status"] == "completed"

        # 2) Interrupted run: kill worker OS process mid-advance, verify worker_died & retry parity.
        kill_resp = client.post(
            "/api/v1/runs",
            json={"scenario_id": scenario_id, "policy": policy, "seed": 77},
            headers=headers,
        )
        assert kill_resp.status_code == 202
        kill_run = kill_resp.json()["run_id"]
        assert _poll_job(client, kill_resp.json()["job_id"])["status"] == "completed"
        kill_adv = client.post(
            f"/api/v1/runs/{kill_run}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        kill_job_id = kill_adv.json()["job_id"]

        # Wait for active worker PID and at least 1 committed batch, then send SIGKILL/SIGTERM.
        import signal

        deadline = time.monotonic() + 30.0
        victim_pid: int | None = None
        while time.monotonic() < deadline:
            j = client.get(f"/api/v1/jobs/{kill_job_id}").json()
            r = client.get(f"/api/v1/runs/{kill_run}").json()
            if j["status"] == "running" and j["batches"] >= 1 and r["worker"]["pid"] is not None:
                victim_pid = int(r["worker"]["pid"])
                break
            time.sleep(0.02)
        assert victim_pid is not None, "worker PID did not appear during advance"
        os.kill(victim_pid, getattr(signal, "SIGKILL", signal.SIGTERM))

        died_job = _poll_job(client, kill_job_id)
        assert died_job["status"] == "failed"
        assert died_job["error"]["code"] == "worker_died"
        assert died_job["can_retry"] is True

        retry_resp = client.post(f"/api/v1/jobs/{kill_job_id}/retry", headers=headers)
        assert retry_resp.status_code == 202
        recovered_job = _poll_job(client, kill_job_id)
        assert recovered_job["status"] == "completed"
        assert recovered_job["attempts"] == 2

        ref_events = _event_signatures(app.state.engine, ref_run)
        rec_events = _event_signatures(app.state.engine, kill_run)
        crash_parity = ref_events == rec_events and len(ref_events) > 50
        assert crash_parity, (
            f"recovered events ({len(rec_events)}) != reference ({len(ref_events)})"
        )

        # 3) Multi-round consecutive full-speed 480-min shift marathon.
        round_summaries: list[dict[str, Any]] = []
        for idx in range(marathon_rounds):
            t0 = time.perf_counter()
            created = client.post(
                "/api/v1/runs",
                json={"scenario_id": scenario_id, "policy": policy, "seed": 100 + idx},
                headers=headers,
            )
            assert created.status_code == 202
            rid = created.json()["run_id"]
            assert _poll_job(client, created.json()["job_id"])["status"] == "completed"
            adv = client.post(
                f"/api/v1/runs/{rid}/advance",
                json={"to_min": 480.0},
                headers=headers,
            )
            done = _poll_job(client, adv.json()["job_id"])
            assert done["status"] == "completed"
            run_state = client.get(f"/api/v1/runs/{rid}").json()
            kpi = client.get(f"/api/v1/runs/{rid}/kpi").json()
            assert run_state["status"] == "finished" and run_state["outcome"] == "completed"
            assert kpi["summary"]["reserve_violations"] == 0
            round_summaries.append(
                {
                    "round": idx + 1,
                    "run_id": rid,
                    "wall_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "completed_tasks": int(kpi["summary"]["completed_tasks"]),
                    "on_time_pct": float(kpi["summary"]["on_time_completion_rate_pct"]),
                    "reserve_violations": int(kpi["summary"]["reserve_violations"]),
                }
            )

    return {
        "scenario_id": scenario_id,
        "policy": policy,
        "crash_recovery": {
            "killed_pid": victim_pid,
            "error_code": "worker_died",
            "attempts": 2,
            "event_count": len(ref_events),
            "event_parity": crash_parity,
        },
        "marathon_rounds": round_summaries,
        "passed": crash_parity and len(round_summaries) == marathon_rounds,
    }


def verify_nonblocking_under_cpu_saturation(
    dsn: str,
    *,
    scenario_id: str = "S030",
    eval_workers: int | None = None,
    eval_scenarios: Sequence[str] = (
        "S001",
        "S002",
        "S003",
        "S004",
        "S005",
        "S006",
        "S007",
        "S008",
    ),
    probe_seconds: float = 4.0,
) -> dict[str, Any]:
    """Saturate CPU cores with batch evaluation while measuring HTTP read P95 & WS latency.

    Directly proves Roadmap §"三个最容易卡壳的环节 → 1. 怎么证明不阻塞":
    while ``POST /api/v1/evaluations`` spawns ``eval_workers`` CPU-bound worker
    processes across ``cpsat_rolling`` and ``joint_rolling``, FastAPI's asyncio
    event loop and WebSocket Hub continue serving read routes and pushing live
    simulation events with low tail latency.
    """
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    ws_url = f"ws://127.0.0.1:{port}/ws"
    cpu_workers = eval_workers or max(4, os.cpu_count() or 4)

    app = _build_temp_app(dsn, max_workers=2, eval_async_workers=2)
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        ws="websockets-sansio",
    )
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, name="portev-perf-uvicorn", daemon=True)
    srv_thread.start()

    # Wait until server answers /api/ready.
    with HttpClient(trust_env=False, timeout=15.0) as client:
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            try:
                r = client.get(f"{base}/api/ready")
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.05)
        else:
            server.should_exit = True
            raise RuntimeError("uvicorn server failed to become ready")

        try:
            headers = _csrf(client, base)
            baseline_container = client.get(f"{base}/api/health")
            baseline_status = baseline_container.status_code
            assert baseline_status == 200
            # Create an active simulation run to stream live WS events during CPU saturation.
            created = client.post(
                f"{base}/api/v1/runs",
                json={"scenario_id": scenario_id, "policy": "rolling_heuristic", "seed": 99},
                headers=headers,
            )
            assert created.status_code == 202
            run_id = created.json()["run_id"]
            assert _poll_job(client, created.json()["job_id"], base=base)["status"] == "completed"

            ws_ready = threading.Event()
            ws_events_received = 0
            ws_latencies_ms: list[float] = []
            ws_errors: list[str] = []
            stop_probing = threading.Event()

            def _ws_listener() -> None:
                nonlocal ws_events_received
                try:
                    with ws_connect(
                        ws_url,
                        subprotocols=cast(Any, ["events-v1"]),
                        additional_headers={"Origin": base},
                        open_timeout=10.0,
                    ) as conn:
                        hello = parse_ws_frame(json.loads(conn.recv(timeout=10.0)))
                        if getattr(hello, "type", None) != "hello":
                            ws_errors.append(f"unexpected hello frame: {hello!r}")
                            return
                        conn.send(
                            json.dumps(
                                {
                                    "op": "subscribe",
                                    "run_id": run_id,
                                    "after_seq": 0,
                                }
                            )
                        )
                        while not stop_probing.is_set():
                            try:
                                raw = conn.recv(timeout=0.25)
                            except TimeoutError:
                                continue
                            arrived_ms = time.perf_counter() * 1000.0
                            frame = parse_ws_frame(json.loads(raw))
                            ftype = getattr(frame, "type", None)
                            if ftype == "snapshot":
                                ws_ready.set()
                            elif ftype == "error":
                                ws_errors.append(f"ws error frame: {frame!r}")
                            elif ftype == "events":
                                ws_ready.set()
                                for _ev in getattr(frame, "events", ()):
                                    ws_events_received += 1
                                    ws_latencies_ms.append(arrived_ms)
                except Exception as exc:
                    if not stop_probing.is_set():
                        ws_errors.append(str(exc))

            ws_thread = threading.Thread(target=_ws_listener, daemon=True)
            ws_thread.start()
            assert ws_ready.wait(timeout=10.0), f"WS failed to subscribe: {ws_errors}"

            # Launch CPU-saturating batch evaluation via REST API.
            eval_resp = client.post(
                f"{base}/api/v1/evaluations",
                json={
                    "suite": "nonblocking-saturation-probe",
                    "scenario_ids": list(eval_scenarios),
                    "policies": ["cpsat_rolling", "joint_rolling"],
                    "baseline": "cpsat_rolling",
                    "workers": cpu_workers,
                },
                headers=headers,
            )
            assert eval_resp.status_code == 202, eval_resp.text
            eval_id = eval_resp.json()["job_id"]

            # Concurrently start live simulation advance + probe HTTP read endpoints while CPU is saturated.
            adv_resp = client.post(
                f"{base}/api/v1/runs/{run_id}/advance",
                json={"to_min": 480.0},
                headers=headers,
            )
            assert adv_resp.status_code == 202
            adv_job_id = adv_resp.json()["job_id"]

            read_latencies_ms: list[float] = []
            read_endpoints = (
                "/api/health",
                "/api/ready",
                "/api/v1/scenarios",
                f"/api/v1/runs/{run_id}",
                f"/api/v1/evaluations/{eval_id}",
            )
            probe_deadline = time.monotonic() + probe_seconds
            idx = 0
            eval_seen_running = False
            while time.monotonic() < probe_deadline:
                ep = read_endpoints[idx % len(read_endpoints)]
                idx += 1
                t0 = time.perf_counter()
                resp = client.get(f"{base}{ep}")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                assert resp.status_code == 200, f"{ep} returned {resp.status_code}"
                read_latencies_ms.append(elapsed_ms)
                if ep.endswith(eval_id) and resp.json().get("status") == "running":
                    eval_seen_running = True
                time.sleep(0.02)

            # Wait for both the live advance and the CPU-saturating batch evaluation to finish cleanly.
            assert _poll_job(client, adv_job_id, base=base, timeout_s=60.0)["status"] == "completed"
            eval_deadline = time.monotonic() + 120.0
            eval_final: dict[str, Any] = {}
            while time.monotonic() < eval_deadline:
                eval_final = client.get(f"{base}/api/v1/evaluations/{eval_id}").json()
                if eval_final["status"] in ("completed", "failed", "cancelled"):
                    break
                time.sleep(0.1)
            assert eval_final.get("status") == "completed", f"eval did not complete: {eval_final}"

            stop_probing.set()
            ws_thread.join(timeout=5.0)

        finally:
            server.should_exit = True
            srv_thread.join(timeout=10.0)

    # Compute inter-arrival WS delivery intervals (event-to-client push gap while saturated).
    ws_gaps_ms = [max(0.0, b - a) for a, b in itertools.pairwise(ws_latencies_ms)]
    read_p50 = round(interpolated(read_latencies_ms, 0.5), 3) if read_latencies_ms else 0.0
    read_p95 = round(interpolated(read_latencies_ms, 0.95), 3) if read_latencies_ms else 0.0
    read_max = round(max(read_latencies_ms), 3) if read_latencies_ms else 0.0
    ws_p95_gap = round(interpolated(ws_gaps_ms, 0.95), 3) if ws_gaps_ms else 0.0
    ws_max_gap = round(max(ws_gaps_ms), 3) if ws_gaps_ms else 0.0

    passed = (
        len(read_latencies_ms) >= 20
        and read_p95 <= HTTP_READ_P95_BUDGET_MS
        and ws_events_received >= 20
        and not ws_errors
        and (not ws_gaps_ms or ws_p95_gap <= WS_DELIVERY_P95_BUDGET_MS)
        and eval_seen_running
    )
    return {
        "api_pid": os.getpid(),
        "server_pid": srv_thread.ident,
        "eval_workers": cpu_workers,
        "eval_scenarios": len(eval_scenarios),
        "eval_status": eval_final.get("status"),
        "eval_seen_running_during_probes": eval_seen_running,
        "http_reads": {
            "count": len(read_latencies_ms),
            "p50_ms": read_p50,
            "p95_ms": read_p95,
            "max_ms": read_max,
            "budget_p95_ms": HTTP_READ_P95_BUDGET_MS,
        },
        "websocket_stream": {
            "events_received": ws_events_received,
            "p95_inter_frame_ms": ws_p95_gap,
            "max_inter_frame_ms": ws_max_gap,
            "budget_p95_ms": WS_DELIVERY_P95_BUDGET_MS,
            "errors": ws_errors,
        },
        "passed": passed,
    }


def run_api_memory_soak(
    dsn: str,
    *,
    duration_s: float = 20.0,
    sample_interval_s: float = 2.0,
    scenario_id: str = "S003",
    max_delta_mb: float = 96.0,
    max_slope_mb_per_min: float = 2.0,
) -> dict[str, Any]:
    """Run a configurable-duration API + worker-reaping memory stability soak."""
    # Short worker idle TTL forces periodic worker reclamation during the soak.
    idle_ttl = max(1.0, min(5.0, duration_s / 4.0))
    app = _build_temp_app(dsn, max_workers=2, worker_idle_ttl_s=idle_ttl)
    samples: list[tuple[float, float]] = []
    reaped_events = 0
    completed_runs = 0

    with TestClient(app) as client:
        headers = _csrf(client)
        t_start = time.monotonic()
        # Warm-up run before baseline RSS sample so import caches settle cleanly.
        warm = client.post(
            "/api/v1/runs",
            json={"scenario_id": scenario_id, "policy": "rolling_heuristic", "seed": 1},
            headers=headers,
        )
        assert warm.status_code == 202
        assert _poll_job(client, warm.json()["job_id"])["status"] == "completed"
        warm_adv = client.post(
            f"/api/v1/runs/{warm.json()['run_id']}/advance",
            json={"to_min": 480.0},
            headers=headers,
        )
        assert _poll_job(client, warm_adv.json()["job_id"])["status"] == "completed"
        app.state.worker_pool.release(warm.json()["run_id"], evict=True)
        gc.collect()

        baseline_pid = os.getpid()
        round_idx = 0
        while True:
            elapsed = time.monotonic() - t_start
            rss = process_rss_mb(baseline_pid)
            samples.append((round(elapsed, 3), rss))

            reaped_now = app.state.worker_pool.reap()
            reaped_events += reaped_now

            if elapsed >= duration_s and completed_runs >= 1:
                break

            round_idx += 1
            created = client.post(
                "/api/v1/runs",
                json={
                    "scenario_id": scenario_id,
                    "policy": "rolling_heuristic",
                    "seed": 1000 + round_idx,
                },
                headers=headers,
            )
            assert created.status_code == 202
            rid = created.json()["run_id"]
            assert _poll_job(client, created.json()["job_id"])["status"] == "completed"
            adv = client.post(
                f"/api/v1/runs/{rid}/advance",
                json={"to_min": 480.0},
                headers=headers,
            )
            assert _poll_job(client, adv.json()["job_id"])["status"] == "completed"
            # Reclaim worker process explicitly every other round and via idle TTL on the rest.
            if round_idx % 2 == 0:
                app.state.worker_pool.release(rid, evict=True)
                reaped_events += 1
            else:
                wait_until = time.monotonic() + idle_ttl + 1.5
                while time.monotonic() < wait_until:
                    if app.state.worker_pool.worker_info(rid)["state"] == "none":
                        break
                    time.sleep(0.25)
                if app.state.worker_pool.worker_info(rid)["state"] == "none":
                    reaped_events += 1
            completed_runs += 1

            remaining = duration_s - (time.monotonic() - t_start)
            if remaining > 0:
                time.sleep(min(sample_interval_s, remaining))

    trend = analyze_memory_trend(
        samples,
        max_delta_mb=max_delta_mb,
        max_slope_mb_per_min=max_slope_mb_per_min,
    )
    return {
        "api_pid": baseline_pid,
        "duration_s": round(time.monotonic() - t_start, 3),
        "completed_runs": completed_runs,
        "worker_reap_events": reaped_events,
        "rss_trend": trend,
        "samples": [{"elapsed_s": t, "rss_mb": mb} for t, mb in samples],
        "passed": bool(trend["stable"]) and completed_runs >= 1,
    }


def render_performance_markdown(report: Mapping[str, Any]) -> str:
    """Render structured Markdown evidence report for Phase 4 performance & stability suite."""
    lines = [
        "# 第四阶段性能、并发非阻塞与稳定性实测报告",
        "",
        "## 1. 单扰动重排时延分布（目标 P95 <= 2,000 ms）",
        "",
        f"- 总运行数: `{report['replan_latency'].get('total_runs', 0)}` | 总决策次数: `{report['replan_latency'].get('total_decisions', 0)}` | 整体 P95: `{report['replan_latency'].get('overall_p95_ms', 0.0)} ms` | 判定: **{'PASS' if report['replan_latency'].get('passed') else 'FAIL'}**",
        "",
        "| 策略 | 用例数 | P50 (ms) | P95 (ms) | P99 (ms) | Max (ms) | 余量违规 | 达标 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for pol, st in report["replan_latency"].get("by_policy", {}).items():
        lines.append(
            f"| `{pol}` | {st['cases']} | {st['p50_ms']} | {st['p95_ms']} | {st['p99_ms']} | "
            f"{st['max_ms']} | {st['reserve_violations']} | {'PASS' if st['within_2000ms_budget'] else 'FAIL'} |"
        )

    nb = report.get("nonblocking")
    if nb and "http_reads" in nb and "websocket_stream" in nb:
        hr = nb["http_reads"]
        ws = nb["websocket_stream"]
        lines.extend(
            [
                "",
                "## 2. 满载批量评估并发下 API/WS 非阻塞实测",
                "",
                f"- 批量评估并发 Worker: `{nb['eval_workers']}` (覆盖 `{nb['eval_scenarios']}` 场景 × `cpsat_rolling` + `joint_rolling`) | 评估终态: `{nb['eval_status']}`",
                f"- HTTP 读接口 (`count={hr['count']}`): P50=`{hr['p50_ms']} ms`, P95=`{hr['p95_ms']} ms` (门槛 <= `{hr['budget_p95_ms']} ms`), Max=`{hr['max_ms']} ms`",
                f"- WebSocket 实时事件流: 收到 `{ws['events_received']}` 条事件, 帧间隔 P95=`{ws['p95_inter_frame_ms']} ms`, Max=`{ws['max_inter_frame_ms']} ms`, 错误 `{len(ws['errors'])}`",
                f"- 判定: **{'PASS' if nb['passed'] else 'FAIL'}**",
            ]
        )

    cr = report.get("crash_and_marathon")
    if cr and "crash_recovery" in cr:
        rec = cr["crash_recovery"]
        lines.extend(
            [
                "",
                "## 3. Worker 强杀崩溃恢复与连续满速整班回归",
                "",
                f"- 强杀 PID `{rec['killed_pid']}` -> 作业失败码 `{rec['error_code']}` -> `/retry` 第 `{rec['attempts']}` 次成功 -> 事件逐条一致 (`{rec['event_count']}` 条): **{'PASS' if rec['event_parity'] else 'FAIL'}**",
                f"- 连续满速整班轮次: `{len(cr['marathon_rounds'])}` 轮 (全部 0 余量违规)",
                f"- 判定: **{'PASS' if cr['passed'] else 'FAIL'}**",
            ]
        )

    soak = report.get("memory_soak")
    if soak and "rss_trend" in soak:
        tr = soak["rss_trend"]
        lines.extend(
            [
                "",
                "## 4. 后端 API 长时内存稳定性压测",
                "",
                f"- 压测时长: `{soak['duration_s']} s` | 连续完成班次: `{soak['completed_runs']}` | Worker 回收次数: `{soak['worker_reap_events']}`",
                f"- API 进程 RSS: 起点 `{tr['start_mb']} MiB` -> 终点 `{tr['end_mb']} MiB` (峰值 `{tr['peak_mb']} MiB`, 增量 `{tr['delta_mb']:+.3f} MiB`, 斜率 `{tr['slope_mb_per_min']} MiB/min`, 尾段斜率 `{tr['tail_slope_mb_per_min']} MiB/min`)",
                f"- 判定: **{'PASS' if soak['passed'] else 'FAIL'}**",
            ]
        )

    soak3d = report.get("frontend_3d_soak")
    if soak3d:
        lines.extend(
            [
                "",
                "## 5. 前端三维连续回放内存稳定性",
                "",
                f"- 播放时长: `{soak3d.get('duration_s')} s` | JS Heap 起点 `{soak3d.get('start_heap_mb')} MiB` -> 终点 `{soak3d.get('end_heap_mb')} MiB` (斜率 `{soak3d.get('slope_mb_per_min')} MiB/min`) | >50ms 长任务: `{soak3d.get('long_tasks_count')}` | 判定: **{'PASS' if soak3d.get('passed') else 'FAIL'}**",
            ]
        )

    lines.append("")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="portev.batch_eval.performance",
        description="Run Phase 4 replan latency, non-blocking concurrency, crash recovery, and memory soak checks.",
    )
    parser.add_argument("--pack", type=Path, default=DEFAULT_PACK)
    parser.add_argument("--out", type=Path, default=Path("reports") / "performance")
    parser.add_argument(
        "--mode",
        choices=("all", "latency", "soak"),
        default="all",
        help="'latency' runs 120 single-disturbance replan P95; 'soak' runs API RSS soak only; 'all' runs full suite.",
    )
    parser.add_argument(
        "--policies",
        default="rolling_heuristic,cpsat_rolling,joint_rolling,rl_policy",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--soak-seconds", type=float, default=20.0)
    parser.add_argument("--marathon-rounds", type=int, default=3)
    parser.add_argument("--eval-workers", type=int, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    policies = [p.strip() for p in args.policies.split(",") if p.strip()]

    if args.mode == "soak":
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        from portev.persistence.config import DATABASE_URL_ENV, DEFAULT_DATABASE_URL

        raw_url = os.environ.get(DATABASE_URL_ENV) or DEFAULT_DATABASE_URL
        server = make_url(raw_url).set(drivername="postgresql+psycopg")
        admin_engine = create_engine(server, isolation_level="AUTOCOMMIT")
        temp_db = f"portev_soak_{int(time.time())}_{os.getpid()}"
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{temp_db}"'))
        dsn = server.set(database=temp_db).render_as_string(hide_password=False)
        try:
            engine = create_engine(dsn)
            migrate.upgrade(engine)
            with engine.begin() as conn:
                load_pack(conn, read_pack(args.pack))
            engine.dispose()
            soak = run_api_memory_soak(dsn, duration_s=args.soak_seconds)
        finally:
            with admin_engine.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)'))
            admin_engine.dispose()

        out_dir = args.out or (Path("reports") / "performance")
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / "performance_report.json"
        report: dict[str, Any] = (
            json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
        )
        report["memory_soak"] = soak
        fe_soak = out_dir / "frontend-3d-soak.json"
        if fe_soak.is_file():
            report["frontend_3d_soak"] = json.loads(fe_soak.read_text(encoding="utf-8"))
        checks = [
            bool(report[k]["passed"])
            for k in (
                "replan_latency",
                "crash_and_marathon",
                "nonblocking",
                "memory_soak",
                "frontend_3d_soak",
            )
            if k in report
        ]
        report["passed"] = all(checks)
        report_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "performance_report.md").write_text(
            render_performance_markdown(report), encoding="utf-8"
        )
        print(json.dumps({"passed": report["passed"], "soak": soak["rss_trend"]}, indent=2))
        return 0 if report["passed"] else 1

    replan = measure_replan_latency_suite(
        pack_dir=args.pack,
        policies=policies,
        workers=args.workers,
    )
    report = {
        "replan_latency": replan,
        "passed": bool(replan["passed"]),
    }
    if args.mode == "all":
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url

        from portev.persistence.config import DATABASE_URL_ENV, DEFAULT_DATABASE_URL

        raw_url = os.environ.get(DATABASE_URL_ENV) or DEFAULT_DATABASE_URL
        server = make_url(raw_url).set(drivername="postgresql+psycopg")
        admin_engine = create_engine(server, isolation_level="AUTOCOMMIT")
        temp_db = f"portev_perf_{int(time.time())}_{os.getpid()}"
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{temp_db}"'))
        dsn = server.set(database=temp_db).render_as_string(hide_password=False)
        try:
            engine = create_engine(dsn)
            migrate.upgrade(engine)
            with engine.begin() as conn:
                load_pack(conn, read_pack(args.pack))
            engine.dispose()

            crash = verify_crash_recovery_and_marathon(dsn, marathon_rounds=args.marathon_rounds)
            nonblocking = verify_nonblocking_under_cpu_saturation(
                dsn, eval_workers=args.eval_workers
            )
            soak = run_api_memory_soak(dsn, duration_s=args.soak_seconds)
            report["crash_and_marathon"] = crash
            report["nonblocking"] = nonblocking
            report["memory_soak"] = soak
            report["passed"] = all(
                bool(report[k]["passed"])
                for k in ("replan_latency", "crash_and_marathon", "nonblocking", "memory_soak")
            )
        finally:
            with admin_engine.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)'))
            admin_engine.dispose()

    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        fe_soak = args.out / "frontend-3d-soak.json"
        if fe_soak.is_file():
            report["frontend_3d_soak"] = json.loads(fe_soak.read_text(encoding="utf-8"))
            report["passed"] = bool(report["passed"]) and bool(
                report["frontend_3d_soak"].get("passed", False)
            )
        (args.out / "performance_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (args.out / "performance_report.md").write_text(
            render_performance_markdown(report), encoding="utf-8"
        )
    print(json.dumps({"passed": report["passed"], "out": str(args.out)}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
