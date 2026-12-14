"""Offline MAPPO training CLI writing checkpoints, curve JSON, and optional DB registration."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from portev.persistence.config import database_url
from portev.persistence.engine import create_db_engine
from portev.persistence.rl_models import register_rl_model
from portev.rl.encoder import OBS_SCHEMA_VERSION
from portev.rl.trainer import MappoTrainConfig, train_mappo
from portev.sim import SimScenario, load_scenario

DEFAULT_WEIGHTS_DIR = Path("var") / "rl_models"


def _load_training_scenarios(selector: str, pack_dir: Path) -> list[SimScenario]:
    from portev.batch_eval.pack_scenarios import contracts_from_pack
    from portev.persistence.pack import read_pack

    raw = contracts_from_pack(read_pack(pack_dir))
    text = selector.strip()
    if text == "all":
        chosen = sorted(raw)
    elif text in ("normal", "peak", "stress"):
        chosen = sorted(sid for sid, data in raw.items() if data.get("load_regime") == text)
    else:
        chosen = [part.strip() for part in text.split(",") if part.strip()]
        missing = [sid for sid in chosen if sid not in raw]
        if missing:
            raise ValueError(f"unknown scenario ids: {', '.join(missing)}")
    return [load_scenario(raw[sid]) for sid in chosen]


def run_training(
    *,
    scenarios_selector: str = "S001,S003,S006",
    pack_dir: Path = Path("docs") / "数据集",
    config: MappoTrainConfig | None = None,
    out_dir: Path = DEFAULT_WEIGHTS_DIR,
    model_id: str | None = None,
    report_path: Path | None = None,
    register_db: bool = False,
    db_url: str | None = None,
) -> dict[str, Any]:
    """Train MAPPO, save weights + JSON curve, and optionally register in ``rl_model``."""
    cfg = config or MappoTrainConfig()
    scenarios = _load_training_scenarios(scenarios_selector, pack_dir)
    resolved_id = model_id or f"mappo-s{cfg.seed}-e{cfg.episodes}"
    ckpt_path = out_dir / f"{resolved_id}.pt"
    result = train_mappo(scenarios, cfg, checkpoint_path=ckpt_path)
    assert result.weights_hash is not None

    payload: dict[str, Any] = {
        "model_id": resolved_id,
        "algorithm": "mappo",
        "obs_schema_version": OBS_SCHEMA_VERSION,
        "seed": cfg.seed,
        "episodes": cfg.episodes,
        "scenarios": [s.scenario_id for s in scenarios],
        "weights_path": str(ckpt_path.as_posix()),
        "weights_hash": result.weights_hash,
        "wall_s": round(result.wall_s, 3),
        "curve": [ep.to_dict() for ep in result.curve],
    }

    resolved_report = report_path or (out_dir / f"{resolved_id}.curve.json")
    resolved_report.parent.mkdir(parents=True, exist_ok=True)
    resolved_report.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    payload["report_path"] = str(resolved_report.as_posix())

    if register_db:
        engine = create_db_engine(db_url or database_url())
        try:
            with engine.begin() as conn:
                final_rew = payload["curve"][-1]["total_reward"] if payload["curve"] else 0.0
                register_rl_model(
                    conn,
                    model_id=resolved_id,
                    algorithm="mappo",
                    train_run_ref=f"train-s{cfg.seed}-e{cfg.episodes}",
                    weights_path=payload["weights_path"],
                    weights_hash=result.weights_hash,
                    obs_schema_version=OBS_SCHEMA_VERSION,
                    metrics={
                        "episodes": cfg.episodes,
                        "final_reward": final_rew,
                        "wall_s": payload["wall_s"],
                    },
                )
        finally:
            engine.dispose()
        payload["registered_in_db"] = True
    else:
        payload["registered_in_db"] = False

    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Train deterministic MAPPO policy on port scenarios."
    )
    parser.add_argument(
        "--scenarios", default="S001,S003,S006", help="Scenario IDs, regime, or 'all'."
    )
    parser.add_argument("--pack-dir", type=Path, default=Path("docs") / "数据集")
    parser.add_argument("--episodes", type=int, default=4)
    parser.add_argument("--seed", type=int, default=20261214)
    parser.add_argument("--lr", type=float, default=2e-3)
    parser.add_argument("--d-model", type=int, default=32)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_WEIGHTS_DIR)
    parser.add_argument("--model-id", default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--register-db", action="store_true")
    parser.add_argument("--db-url", default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = MappoTrainConfig(
        episodes=args.episodes,
        seed=args.seed,
        lr=args.lr,
        d_model=args.d_model,
    )
    summary = run_training(
        scenarios_selector=args.scenarios,
        pack_dir=args.pack_dir,
        config=cfg,
        out_dir=args.out_dir,
        model_id=args.model_id,
        report_path=args.report,
        register_db=args.register_db,
        db_url=args.db_url,
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


__all__ = ["DEFAULT_WEIGHTS_DIR", "build_parser", "main", "run_training"]
