"""Tests for ``portev.train`` CLI, curve report output, and ``rl_model`` DB registration."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from portev.persistence.config import database_url
from portev.persistence.engine import create_db_engine
from portev.persistence.rl_models import get_rl_model, list_rl_models, register_rl_model
from portev.rl.trainer import MappoTrainConfig
from portev.train import main, run_training
from portev.train.cli import _load_training_scenarios


def test_train_cli_produces_checkpoint_and_reproducible_curve(tmp_path: Path) -> None:
    out_a = tmp_path / "run_a"
    out_b = tmp_path / "run_b"
    rep_a = out_a / "curve.json"
    rep_b = out_b / "curve.json"

    rc_a = main(
        [
            "--scenarios",
            "S006",
            "--episodes",
            "1",
            "--seed",
            "20261214",
            "--out-dir",
            str(out_a),
            "--model-id",
            "mappo-test-a",
            "--report",
            str(rep_a),
        ]
    )
    rc_b = main(
        [
            "--scenarios",
            "S006",
            "--episodes",
            "1",
            "--seed",
            "20261214",
            "--out-dir",
            str(out_b),
            "--model-id",
            "mappo-test-b",
            "--report",
            str(rep_b),
        ]
    )
    assert rc_a == 0 and rc_b == 0

    data_a = json.loads(rep_a.read_text(encoding="utf-8"))
    data_b = json.loads(rep_b.read_text(encoding="utf-8"))
    assert data_a["model_id"] == "mappo-test-a"

    def _strip_wall(rows: list[dict[str, object]]) -> list[dict[str, object]]:
        return [{k: v for k, v in r.items() if k != "wall_s"} for r in rows]

    assert _strip_wall(data_a["curve"]) == _strip_wall(data_b["curve"])
    assert data_a["weights_hash"] == data_b["weights_hash"]
    assert (out_a / "mappo-test-a.pt").exists()
    assert (out_a / "mappo-test-a.pt.json").exists()


def test_train_cli_scenario_selector_regimes_and_errors(tmp_path: Path) -> None:
    pack = Path("docs") / "数据集"
    stress = _load_training_scenarios("stress", pack)
    assert len(stress) == 10
    with pytest.raises(ValueError, match="unknown scenario ids"):
        _load_training_scenarios("S999", pack)

    summary = run_training(
        scenarios_selector="S001",
        config=MappoTrainConfig(episodes=1, seed=7, lr=1e-3, d_model=16),
        out_dir=tmp_path,
        register_db=False,
    )
    assert summary["registered_in_db"] is False
    assert Path(summary["weights_path"]).exists()


def test_rl_model_db_registration_roundtrip(tmp_path: Path) -> None:
    db_url = os.environ.get("PORTEV_TEST_DATABASE_URL") or database_url()
    engine = create_db_engine(db_url)
    model_id = "TEST-MAPPO-UNIT-001"
    try:
        with engine.begin() as conn:
            with pytest.raises(ValueError, match="model_id"):
                register_rl_model(
                    conn,
                    model_id="  ",
                    algorithm="mappo",
                    weights_path="x.pt",
                    weights_hash="a" * 64,
                    obs_schema_version="portev.obs.v1",
                )
            with pytest.raises(ValueError, match="64-character"):
                register_rl_model(
                    conn,
                    model_id=model_id,
                    algorithm="mappo",
                    weights_path="x.pt",
                    weights_hash="short",
                    obs_schema_version="portev.obs.v1",
                )
            saved_id = register_rl_model(
                conn,
                model_id=model_id,
                algorithm="mappo",
                train_run_ref="unit-train-1",
                weights_path=str((tmp_path / "m.pt").as_posix()),
                weights_hash="a" * 64,
                obs_schema_version="portev.obs.v1",
                metrics={"final_reward": 12.5},
            )
            assert saved_id == model_id
            fetched = get_rl_model(conn, model_id)
            assert fetched is not None
            assert fetched["weights_hash"] == "a" * 64
            assert fetched["metrics"] == {"final_reward": 12.5}
            all_ids = {row["model_id"] for row in list_rl_models(conn)}
            assert model_id in all_ids
            # Clean up test row so development DB stays tidy.
            from sqlalchemy import delete

            from portev.persistence.evaluation import RlModel

            conn.execute(delete(RlModel).where(RlModel.model_id == model_id))
    finally:
        engine.dispose()
