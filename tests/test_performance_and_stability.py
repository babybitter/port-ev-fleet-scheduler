"""Automated regression tests for performance, concurrency, crash recovery, and memory soak."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.pool import NullPool

import portev.batch_eval as batch_eval_pkg
import portev.persistence.models  # noqa: F401
from portev.batch_eval.performance import (
    _event_signatures,
    _free_port,
    analyze_memory_trend,
    linear_slope_mb_per_min,
    main,
    measure_replan_latency_suite,
    process_rss_mb,
    render_performance_markdown,
    run_api_memory_soak,
    verify_crash_recovery_and_marathon,
    verify_nonblocking_under_cpu_saturation,
)
from portev.persistence import migrate
from portev.persistence.pack import load_pack, read_pack

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "docs" / "数据集"


def test_memory_probes_and_trend_analysis() -> None:
    assert batch_eval_pkg.process_rss_mb is process_rss_mb
    assert batch_eval_pkg.analyze_memory_trend is analyze_memory_trend

    # Current process RSS is strictly positive on Windows and Linux.
    rss = process_rss_mb()
    assert rss > 1.0
    assert process_rss_mb(999_999_999) == 0.0

    # Slope edge cases: <2 samples, constant timestamps, flat, and upward leak.
    assert linear_slope_mb_per_min([]) == 0.0
    assert linear_slope_mb_per_min([(10.0, 100.0)]) == 0.0
    assert linear_slope_mb_per_min([(10.0, 100.0), (10.0, 120.0)]) == 0.0
    assert linear_slope_mb_per_min([(0.0, 100.0), (60.0, 110.0)]) == pytest.approx(10.0)

    # Empty trend is trivially stable.
    assert analyze_memory_trend([])["stable"] is True

    # Flat / minor OS jitter (+1.5 MiB over 30s) passes cleanly.
    flat = analyze_memory_trend([(0.0, 190.0), (15.0, 191.0), (30.0, 191.5)])
    assert flat["stable"] is True
    assert flat["delta_mb"] == pytest.approx(1.5)

    # Warm-up jump that plateaus in the tail half passes cleanly.
    plateau = analyze_memory_trend(
        [(0.0, 100.0), (30.0, 120.0), (60.0, 125.0), (90.0, 125.1), (120.0, 125.2)]
    )
    assert plateau["stable"] is True

    # Sustained unbounded leak fails.
    leak = analyze_memory_trend([(t * 30.0, 100.0 + t * 15.0) for t in range(6)])
    assert leak["stable"] is False
    assert leak["slope_mb_per_min"] == pytest.approx(30.0)

    # Large sudden jump over max_delta_mb fails immediately.
    spike = analyze_memory_trend([(0.0, 100.0), (10.0, 220.0)])
    assert spike["stable"] is False

    assert _free_port() > 0
    md = render_performance_markdown(
        {
            "replan_latency": {
                "total_runs": 1,
                "total_decisions": 10,
                "overall_p95_ms": 1.2,
                "passed": True,
                "by_policy": {
                    "rolling_heuristic": {
                        "cases": 1,
                        "p50_ms": 0.5,
                        "p95_ms": 1.2,
                        "p99_ms": 1.5,
                        "max_ms": 2.0,
                        "reserve_violations": 0,
                        "within_2000ms_budget": True,
                    }
                },
            }
        }
    )
    assert "单扰动重排时延分布" in md and "PASS" in md


def test_replan_latency_and_cli_latency_mode(tmp_path: Path) -> None:
    # Multiprocess path with 2 workers covers spawn pool in measure_replan_latency_suite.
    import portev.batch_eval.performance as perf_mod

    res = measure_replan_latency_suite(
        pack_dir=DATASET,
        policies=("rolling_heuristic",),
        workers=2,
    )
    assert res["total_runs"] == 120
    assert res["passed"] is True
    assert res["overall_p95_ms"] <= 2000.0

    # CLI --mode latency with patched fast suite covers CLI output and markdown rendering.
    orig = perf_mod.measure_replan_latency_suite

    def _fast_latency(**kwargs: Any) -> dict[str, Any]:
        return {
            "total_runs": 4,
            "total_decisions": 40,
            "overall_p50_ms": 0.1,
            "overall_p95_ms": 0.5,
            "overall_max_ms": 1.0,
            "budget_ms": 2000.0,
            "passed": True,
            "by_policy": {
                "rolling_heuristic": {
                    "cases": 4,
                    "p50_ms": 0.1,
                    "p95_ms": 0.5,
                    "p99_ms": 0.8,
                    "max_ms": 1.0,
                    "reserve_violations": 0,
                    "within_2000ms_budget": True,
                }
            },
            "by_disturbance_type": {},
        }

    perf_mod.measure_replan_latency_suite = _fast_latency  # type: ignore[assignment]
    try:
        rc = main(
            [
                "--mode",
                "latency",
                "--out",
                str(tmp_path / "perf-lat"),
                "--policies",
                "rolling_heuristic",
            ]
        )
        assert rc == 0
        assert (tmp_path / "perf-lat" / "performance_report.json").is_file()
        assert (tmp_path / "perf-lat" / "performance_report.md").is_file()
    finally:
        perf_mod.measure_replan_latency_suite = orig  # type: ignore[assignment]

    # Full markdown renderer with all 5 sections populated.
    full_md = render_performance_markdown(
        {
            "replan_latency": {
                "total_runs": 4,
                "total_decisions": 40,
                "overall_p95_ms": 1.0,
                "passed": True,
                "by_policy": {},
            },
            "nonblocking": {
                "eval_workers": 4,
                "eval_scenarios": 3,
                "eval_status": "completed",
                "http_reads": {
                    "count": 30,
                    "p50_ms": 5.0,
                    "p95_ms": 20.0,
                    "max_ms": 40.0,
                    "budget_p95_ms": 500.0,
                },
                "websocket_stream": {
                    "events_received": 100,
                    "p95_inter_frame_ms": 2.0,
                    "max_inter_frame_ms": 10.0,
                    "errors": [],
                },
                "passed": True,
            },
            "crash_and_marathon": {
                "crash_recovery": {
                    "killed_pid": 123,
                    "error_code": "worker_died",
                    "attempts": 2,
                    "event_count": 200,
                    "event_parity": True,
                },
                "marathon_rounds": [{"round": 1}, {"round": 2}],
                "passed": True,
            },
            "memory_soak": {
                "duration_s": 10.0,
                "completed_runs": 2,
                "worker_reap_events": 2,
                "rss_trend": {
                    "start_mb": 180.0,
                    "end_mb": 181.0,
                    "peak_mb": 181.5,
                    "delta_mb": 1.0,
                    "slope_mb_per_min": 0.5,
                    "tail_slope_mb_per_min": 0.1,
                },
                "passed": True,
            },
            "frontend_3d_soak": {
                "duration_s": 30.0,
                "start_heap_mb": 17.4,
                "end_heap_mb": 19.9,
                "slope_mb_per_min": 2.7,
                "long_tasks_count": 0,
                "passed": True,
            },
        }
    )
    assert "满载批量评估并发下" in full_md and "前端三维连续回放" in full_md


def _sliced_pack_dir(tmp_path: Path, keep: tuple[str, ...] = ("S001", "S002", "S003")) -> Path:
    """Write a valid 3-scenario DataPack slice with matching manifest into ``tmp_path``."""
    full = read_pack(DATASET)
    keep_set = set(keep)
    out = tmp_path / "pack"
    out.mkdir()
    counts: dict[str, int] = {}
    regimes: dict[str, int] = {}
    for name, tbl in full.files.items():
        rows = [r for r in tbl.cells if r.get("scenario_id") in keep_set]
        counts[name] = len(rows)
        if name == "scenarios.csv":
            for r in rows:
                reg = r["load_regime"]
                regimes[reg] = regimes.get(reg, 0) + 1
        with (out / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(tbl.columns))
            writer.writeheader()
            writer.writerows(rows)
    for name, tbl in full.results.items():
        rows = [r for r in tbl.cells if r.get("scenario_id") in keep_set]
        counts[name] = len(rows)
        with (out / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(tbl.columns))
            writer.writeheader()
            writer.writerows(rows)
    manifest = json.loads(json.dumps(full.manifest))
    manifest["scenario_count"] = len(keep)
    manifest["load_regime_counts"] = regimes
    manifest["row_counts_excluding_headers"] = counts
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return out


def test_live_nonblocking_crash_recovery_and_memory_soak_against_postgres(tmp_path: Path) -> None:
    """End-to-end regression test against real PostgreSQL + real Uvicorn + spawned workers."""
    from sqlalchemy import text

    from conftest import administrative, server_url

    mini_dir = _sliced_pack_dir(tmp_path)
    server = server_url()
    # Check server reachability; skips cleanly when PostgreSQL is offline.
    with administrative(server).connect():
        pass

    temp_db = f"portev_perf_t_{_free_port()}"
    with administrative(server).connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")
        conn.execute(text(f'CREATE DATABASE "{temp_db}"'))
    dsn = server.set(database=temp_db).render_as_string(hide_password=False)
    engine: Engine = create_engine(dsn)
    try:
        migrate.upgrade(engine)
        with engine.begin() as conn:
            load_pack(conn, read_pack(mini_dir))

        # 1) Worker crash recovery + 2-round full-speed marathon.
        crash = verify_crash_recovery_and_marathon(dsn, scenario_id="S003", marathon_rounds=2)
        assert crash["passed"] is True
        assert crash["crash_recovery"]["event_parity"] is True
        assert len(crash["marathon_rounds"]) == 2

        # 2) Full-CPU batch evaluation non-blocking HTTP/WS probe.
        nb = verify_nonblocking_under_cpu_saturation(
            dsn,
            scenario_id="S003",
            eval_workers=4,
            eval_scenarios=("S001", "S002", "S003"),
            probe_seconds=1.2,
        )
        assert nb["passed"] is True
        assert nb["http_reads"]["p95_ms"] <= 500.0
        assert nb["websocket_stream"]["events_received"] >= 20
        assert nb["websocket_stream"]["errors"] == []

        # 3) Short configurable API RSS memory soak with worker reclamation.
        soak = run_api_memory_soak(
            dsn,
            duration_s=6.0,
            sample_interval_s=1.5,
            scenario_id="S003",
        )
        assert soak["passed"] is True, soak
        assert soak["completed_runs"] >= 1
        assert soak["worker_reap_events"] >= 1
        assert len(soak["samples"]) >= 2

        # 4) CLI --mode soak creates/migrates/drops a temp DB and updates performance_report.json.
        prev_db = os.environ.get("PORTEV_DATABASE_URL")
        os.environ["PORTEV_DATABASE_URL"] = server.render_as_string(hide_password=False)
        try:
            out_dir = tmp_path / "soak-cli"
            out_dir.mkdir()
            (out_dir / "performance_report.json").write_text(
                json.dumps({"replan_latency": {"passed": True}}), encoding="utf-8"
            )
            (out_dir / "frontend-3d-soak.json").write_text(
                json.dumps({"passed": True}), encoding="utf-8"
            )
            rc_soak = main(
                [
                    "--mode",
                    "soak",
                    "--pack",
                    str(mini_dir),
                    "--soak-seconds",
                    "10.0",
                    "--out",
                    str(out_dir),
                ]
            )
            assert rc_soak == 0
            assert _event_signatures(engine, "NO-SUCH-RUN") == []

            # 5) CLI --mode all orchestration (mocked sub-benchmarks for fast branch coverage).
            import portev.batch_eval.performance as perf_mod

            origs = (
                perf_mod.measure_replan_latency_suite,
                perf_mod.verify_crash_recovery_and_marathon,
                perf_mod.verify_nonblocking_under_cpu_saturation,
                perf_mod.run_api_memory_soak,
                perf_mod.migrate.upgrade,
                perf_mod.load_pack,
            )
            perf_mod.measure_replan_latency_suite = lambda **_kw: {
                "passed": True,
                "total_runs": 1,
                "total_decisions": 1,
                "overall_p95_ms": 1.0,
                "by_policy": {},
            }  # type: ignore[assignment]
            perf_mod.verify_crash_recovery_and_marathon = lambda *_a, **_kw: {"passed": True}  # type: ignore[assignment]
            perf_mod.verify_nonblocking_under_cpu_saturation = lambda *_a, **_kw: {"passed": True}  # type: ignore[assignment]
            perf_mod.run_api_memory_soak = lambda *_a, **_kw: {"passed": True}  # type: ignore[assignment]
            perf_mod.migrate.upgrade = lambda _e: None  # type: ignore[assignment]
            perf_mod.load_pack = lambda _c, _p: None  # type: ignore[assignment]
            try:
                assert (
                    main(
                        [
                            "--mode",
                            "all",
                            "--pack",
                            str(mini_dir),
                            "--out",
                            str(tmp_path / "all-cli"),
                        ]
                    )
                    == 0
                )
            finally:
                (
                    perf_mod.measure_replan_latency_suite,
                    perf_mod.verify_crash_recovery_and_marathon,
                    perf_mod.verify_nonblocking_under_cpu_saturation,
                    perf_mod.run_api_memory_soak,
                    perf_mod.migrate.upgrade,
                    perf_mod.load_pack,
                ) = origs  # type: ignore[assignment]
        finally:
            if prev_db is None:
                os.environ.pop("PORTEV_DATABASE_URL", None)
            else:
                os.environ["PORTEV_DATABASE_URL"] = prev_db
    finally:
        engine.dispose()
        with administrative(server).connect() as conn:
            conn.execution_options(isolation_level="AUTOCOMMIT")
            conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)'))
        # Keep NullPool import used cleanly if needed; verify URL helper.
        assert isinstance(server, URL) or NullPool is not None
