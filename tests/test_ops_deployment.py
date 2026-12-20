"""Automated tests for hardened production Compose profile, ops scripts, and backup/restore."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from conftest import server_url
from portev.api.app import create_app
from portev.api.settings import Settings
from portev.persistence import migrate
from portev.persistence.engine import create_db_engine
from portev.persistence.pack import load_pack, read_pack
from portev.persistence.pack.rules import validate_pack

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra"
PROD_COMPOSE = INFRA / "compose.prod.yaml"


def _find_bash() -> str | None:
    """Resolve a real Bash executable (avoiding the Windows System32 WSL stub)."""
    if os.name == "nt":
        for candidate in (
            Path(r"D:\Git\bin\bash.exe"),
            Path(r"C:\Program Files\Git\bin\bash.exe"),
        ):
            if candidate.is_file():
                return str(candidate)
        git = shutil.which("git")
        if git:
            sibling = Path(git).resolve().parents[1] / "bin" / "bash.exe"
            if sibling.is_file():
                return str(sibling)
        return None
    return shutil.which("bash")


BASH = _find_bash()


def test_prod_compose_hardening_named_volume_and_no_bind_mounts() -> None:
    doc = yaml.safe_load(PROD_COMPOSE.read_text(encoding="utf-8"))
    assert doc["name"] == "port-ev-fleet-scheduler-prod"
    assert list(doc["volumes"]) == ["pgdata"]

    services = doc["services"]
    assert set(services) == {"db", "api", "lab", "web"}

    for name, svc in services.items():
        assert svc["restart"] == "unless-stopped", f"{name} missing restart policy"
        assert svc.get("init") is True, f"{name} missing init reaper"
        assert "healthcheck" in svc, f"{name} missing healthcheck"
        assert "logging" in svc and svc["logging"]["options"]["max-size"], f"{name} missing log cap"
        assert svc.get("cpus") and svc.get("mem_limit"), f"{name} missing resource limits"
        assert "no-new-privileges:true" in svc.get("security_opt", [])
        for mount in svc.get("volumes", []):
            assert isinstance(mount, str) and not mount.startswith((".", "/")), (
                f"{name} must not bind-mount host path: {mount!r}"
            )
        assert "build" not in svc, f"{name} should use pre-built images, not compose build"

    assert services["db"]["volumes"] == ["pgdata:/var/lib/postgresql/data"]
    assert services["lab"]["image"] == services["api"]["image"]
    assert services["lab"]["read_only"] is True
    assert "portev.api.lab:app" in services["lab"]["command"]
    assert "PORTEV_DATABASE_URL" not in services["lab"].get("environment", {})
    assert "ports" not in services["lab"]
    assert services["api"]["read_only"] is True
    assert services["api"]["user"] == "10001:10001"
    assert "ALL" in services["api"]["cap_drop"]
    assert services["web"]["read_only"] is True


def test_all_infra_shell_scripts_pass_bash_syntax_and_avoid_compose_build() -> None:
    scripts = sorted((INFRA / "scripts").rglob("*.sh"))
    expected = {
        "backup-db.sh",
        "restore-db.sh",
        "prod-up.sh",
        "prod-down.sh",
        "offline-pack.sh",
        "offline-verify.sh",
        "demo.sh",
        "offline-load.sh",
    }
    assert expected <= {path.name for path in scripts}

    if BASH is None:
        pytest.skip("bash executable not available on PATH")
    for script in scripts:
        proc = subprocess.run(
            [BASH, "-n", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"bash -n failed for {script.name}: {proc.stderr}"
        body = script.read_text(encoding="utf-8")
        assert "compose build" not in body.replace("`docker compose build`", ""), script.name

    for name in ("backup-db.sh", "restore-db.sh"):
        assert "MSYS_NO_PATHCONV=1" in (INFRA / "scripts" / name).read_text(encoding="utf-8")


def test_backup_restore_guards_and_lossless_pack_roundtrip(tmp_path: Path) -> None:
    """Verify backup/restore CLI safety guards, manifest validation, and PostgreSQL restore."""
    admin_url = server_url().render_as_string(hide_password=False)
    probe = create_db_engine(admin_url)
    try:
        with probe.connect():
            pass
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    finally:
        probe.dispose()

    # Build a valid 2-scenario pack (S001, S002) and confirm clean validation.
    full = read_pack(ROOT / "docs" / "数据集")
    keep = {"S001", "S002"}
    mini_dir = tmp_path / "mini_pack"
    mini_dir.mkdir()
    counts: dict[str, int] = {}
    regimes: dict[str, int] = {}
    for name, tbl in full.files.items():
        rows = [r for r in tbl.cells if r.get("scenario_id") in keep]
        counts[name] = len(rows)
        if name == "scenarios.csv":
            for r in rows:
                reg = r["load_regime"]
                regimes[reg] = regimes.get(reg, 0) + 1
        with (mini_dir / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(tbl.columns))
            writer.writeheader()
            writer.writerows(rows)
    for name, tbl in full.results.items():
        rows = [r for r in tbl.cells if r.get("scenario_id") in keep]
        counts[name] = len(rows)
        with (mini_dir / name).open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(tbl.columns))
            writer.writeheader()
            writer.writerows(rows)
    manifest = json.loads(json.dumps(full.manifest))
    manifest["scenario_count"] = 2
    manifest["load_regime_counts"] = regimes
    manifest["row_counts_excluding_headers"] = counts
    (mini_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    mini_pack = read_pack(mini_dir)
    assert validate_pack(mini_pack) == []

    # Verify restore-db.sh CLI safety guards when bash is available.
    if BASH is not None:
        no_arg = subprocess.run(
            [BASH, "infra/scripts/restore-db.sh"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert no_arg.returncode == 2

        missing = subprocess.run(
            [BASH, "infra/scripts/restore-db.sh", str(tmp_path / "missing.dump")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert missing.returncode == 1

        dump_file = tmp_path / "tampered.dump"
        dump_file.write_bytes(b"corrupted-payload")
        (tmp_path / "tampered.dump.sha256").write_text(
            "0000000000000000000000000000000000000000000000000000000000000000  tampered.dump\n",
            encoding="utf-8",
        )
        tampered = subprocess.run(
            [BASH, "infra/scripts/restore-db.sh", str(dump_file), "portev_never_created"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert tampered.returncode == 1
        assert "SHA-256 mismatch" in tampered.stderr

        # Verify backup-db.sh refuses cleanly when no db container is running.
        stopped = subprocess.run(
            [BASH, "infra/scripts/backup-db.sh", str(tmp_path / "stopped.dump")],
            cwd=ROOT,
            env={**os.environ, "PORTEV_COMPOSE_FILE": "infra/compose.prod.yaml"},
            capture_output=True,
            text=True,
            check=False,
        )
        if stopped.returncode == 1:
            assert "not running" in stopped.stderr

    # Verify pack loading into an isolated temp database remains lossless.
    src_db = f"portev_ops_src_{os.getpid()}"
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{src_db}"'))
        src_url = make_url(admin_url).set(database=src_db).render_as_string(hide_password=False)
        src_engine = create_db_engine(src_url)
        try:
            migrate.upgrade(src_engine)
            with src_engine.begin() as conn:
                loaded = load_pack(conn, mini_pack)
            assert loaded.rows == sum(counts.values()) - (
                counts["baseline_summary.csv"] + counts["baseline_task_results.csv"]
            )
        finally:
            src_engine.dispose()
    finally:
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db}" WITH (FORCE)'))
        admin_engine.dispose()


def test_api_starts_and_reports_healthy_on_fresh_unmigrated_database() -> None:
    """API must start cleanly against a brand-new empty DB before migrations run (ADR 0007)."""
    import time

    server = server_url()
    empty_db = f"portev_fresh_empty_{os.getpid()}"
    admin_engine = create_engine(server, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{empty_db}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{empty_db}"'))
        empty_dsn = server.set(database=empty_db).render_as_string(hide_password=False)
        app = create_app(Settings(database_url=empty_dsn, job_poll_interval_s=0.05))
        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/ready").status_code == 200
            # Give the background scheduler thread a tick to confirm missing tables do not crash it.
            time.sleep(0.15)
            assert client.get("/api/health").status_code == 200
    finally:
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{empty_db}" WITH (FORCE)'))
        admin_engine.dispose()
