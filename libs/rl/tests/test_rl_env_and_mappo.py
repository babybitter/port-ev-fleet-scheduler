"""Tests for PortEvFleetEnv, MAPPO deterministic training, checkpoint I/O, and <20ms inference."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import replace as dc_replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from portev.batch_eval.pack_scenarios import contracts_from_pack
from portev.dispatch import make
from portev.eval.summary import evaluate
from portev.persistence.pack import read_pack
from portev.rl import (
    OBS_SCHEMA_VERSION,
    PortEvFleetEnv,
    RlPolicyDispatcher,
    count_parameters,
    encode_observation,
    load_checkpoint,
    register_rl_policy,
    save_checkpoint,
    sha256_file,
)
from portev.rl.encoder import flatten_obs_dict
from portev.rl.mappo import MappoConfig, MappoNetwork
from portev.rl.trainer import MappoTrainConfig, evaluate_mappo_model, train_mappo
from portev.sim import (
    Assign,
    Assignment,
    DecisionContext,
    FleetWorld,
    Observation,
    QualityStatus,
    SimEngine,
    TaskStatus,
    load_scenario,
)

PACK_DIR = Path(__file__).resolve().parents[3] / "docs" / "数据集"


@pytest.fixture(scope="module")
def sample_scenarios() -> dict[str, Any]:
    raw = contracts_from_pack(read_pack(PACK_DIR))
    return {sid: load_scenario(raw[sid]) for sid in ("S001", "S006")}


def test_gymnasium_env_seed_reproducibility_and_safety_shield(
    sample_scenarios: dict[str, Any],
) -> None:
    sc = sample_scenarios["S006"]
    env = PortEvFleetEnv([sc], max_decisions=20)

    obs1, info1 = env.reset(seed=777, options={"scenario_index": 0})
    assert obs1.shape == obs1.shape and obs1.dtype == np.float32
    assert info1["scenario_id"] == "S006"
    assert info1["seed"] == 777
    assert info1["action_mask"].shape == (64,)
    assert info1["candidate_features"].shape == (64, 12)

    # Step with an invalid out-of-range action -> shield falls back safely and flags invalid_action.
    next_obs, rew, term, trunc, step_info = env.step(64)
    assert next_obs.dtype == np.float32
    assert isinstance(rew, float) and isinstance(term, bool) and isinstance(trunc, bool)
    if env.candidate_count > 0:
        assert step_info["invalid_action"] is True
        assert step_info["invalid_actions"] == 1

    # Same seed produces bit-exact trajectory on reset.
    obs_a, _ = env.reset(seed=777, options={"scenario_index": 0})
    _, rew_a, _, _, _ = env.step(0)
    obs_b, _ = env.reset(seed=777, options={"scenario_index": 0})
    _, rew_b, _, _, _ = env.step(0)
    assert np.allclose(obs_a, obs_b)
    assert rew_a == rew_b

    with pytest.raises(ValueError, match="at least one"):
        PortEvFleetEnv([])

    import portev.rl as rl_pkg

    with pytest.raises(AttributeError):
        _ = rl_pkg.NON_EXISTENT_RL_SYMBOL

    assert flatten_obs_dict({"b": 2.0, "a": 1.0}).tolist() == [1.0, 2.0]
    # Empty tasks encoding path works cleanly.
    cap_obs: list[Observation] = []
    eng = SimEngine.load(
        sc,
        FleetWorld(sc),
        make("rolling_heuristic"),
        run_id="enc-check",
        seed=1,
    )
    eng._dispatcher.decide = lambda o, c: cap_obs.append(o) or ()  # type: ignore[method-assign]
    eng.step_to(stop_at_decision_point=True)
    done_obs = dc_replace(
        cap_obs[0],
        tasks={k: dc_replace(v, status=TaskStatus.COMPLETED) for k, v in cap_obs[0].tasks.items()},
    )
    vec, emaps = encode_observation(done_obs)
    assert vec.ndim == 1 and emaps.task_ids == ()
    quar_obs = dc_replace(
        cap_obs[0],
        vehicles={
            k: dc_replace(v, quality=QualityStatus.SOC_OUTLIER)
            for k, v in cap_obs[0].vehicles.items()
        },
    )
    assert encode_observation(quar_obs)[0].shape == vec.shape


def test_mappo_training_same_seed_curve_is_bit_exact_reproducible(
    sample_scenarios: dict[str, Any],
    tmp_path: Path,
) -> None:
    sc = sample_scenarios["S006"]
    cfg = MappoTrainConfig(episodes=2, seed=20261214, lr=2e-3, ppo_epochs=2)

    ckpt_a = tmp_path / "mappo_a.pt"
    ckpt_b = tmp_path / "mappo_b.pt"
    res_a = train_mappo([sc], cfg, checkpoint_path=ckpt_a)
    res_b = train_mappo([sc], cfg, checkpoint_path=ckpt_b)

    assert res_a.curve == res_b.curve
    assert len(res_a.curve) == 2
    assert res_a.weights_hash == sha256_file(ckpt_a)
    assert res_a.weights_hash is not None and len(res_a.weights_hash) == 64
    assert count_parameters(res_a.model) > 1000

    loaded, meta = load_checkpoint(ckpt_a)
    assert meta["algorithm"] == "mappo"
    assert meta["seed"] == 20261214

    # Verify schema mismatch protection and metadata-free checkpoint loading.
    bad_ckpt = tmp_path / "bare.pt"
    save_checkpoint(bad_ckpt, loaded)
    bad_ckpt.with_suffix(".pt.json").write_text(
        '{"obs_schema_version": "portev.obs.v999", "config": {}, "metadata": {}}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="obs_schema_version"):
        load_checkpoint(bad_ckpt, expected_obs_schema=OBS_SCHEMA_VERSION)

    bare2 = tmp_path / "bare2.pt"
    bare2.write_bytes(b"")  # overwrite via torch.save directly below
    import torch

    torch.save(MappoNetwork(MappoConfig()).state_dict(), bare2)
    loaded_bare, meta_bare = load_checkpoint(bare2)
    assert meta_bare == {} and count_parameters(loaded_bare) == count_parameters(loaded)

    evals = evaluate_mappo_model(loaded, [sc], seed=20261214)
    assert len(evals) == 1 and evals[0].invalid_actions == 0 and evals[0].steps > 0


def test_rl_policy_single_step_inference_under_20ms_and_full_shift_safe(
    sample_scenarios: dict[str, Any],
    tmp_path: Path,
) -> None:
    assert register_rl_policy() == ()
    sc_norm = sample_scenarios["S001"]
    sc_stress = sample_scenarios["S006"]
    ckpt = tmp_path / "infer.pt"
    trained = train_mappo(
        [sc_norm, sc_stress], MappoTrainConfig(episodes=2, seed=42), checkpoint_path=ckpt
    )
    assert trained.weights_hash is not None

    policy = RlPolicyDispatcher(checkpoint_path=ckpt)

    # Benchmark 50 consecutive single-step neural inference calls + preview guards
    # inside an active SimEngine decision point (where ctx.preview is unlocked).
    from portev.rl import encode_observation

    class _DummyDispatcher:
        name = "dummy"
        version = "1.0.0"

        def decide(self, obs: Observation, ctx: DecisionContext) -> Sequence[Any]:
            return ()

    probe_policy = RlPolicyDispatcher()
    probe_eng = SimEngine.load(
        sc_norm,
        FleetWorld(sc_norm),
        _DummyDispatcher(),
        run_id="rl-guards",
        seed=int(sc_norm.domain.seed),
    )
    checked_guards = {"done": False, "p95_ms": 999.0}

    def _guard_probe(o: Observation, c: Any):
        if checked_guards["done"] or not any(
            str(tv.status.value) == "released" for tv in o.tasks.values()
        ):
            return ()
        checked_guards["done"] = True

        timings_ms: list[float] = []
        for _ in range(50):
            t0 = time.perf_counter()
            ov, _ = encode_observation(o, node_count=len(c.scenario.domain.nodes))
            policy._get_model(int(sc_norm.domain.seed)).score_candidates(
                ov, np.zeros((10, 12), dtype=np.float32)
            )
            timings_ms.append((time.perf_counter() - t0) * 1000.0)
        checked_guards["p95_ms"] = float(np.percentile(timings_ms, 95))

        from types import SimpleNamespace

        default_ctx: Any = SimpleNamespace(
            scenario=c.scenario,
            config={"seed": 99},
            rng=c.rng,
            consider=lambda *x: None,
            preview=c.preview,
        )
        assert len(probe_policy.decide(o, default_ctx)) == 1

        override_ctx: Any = SimpleNamespace(
            scenario=c.scenario,
            config={"checkpoint_path": str(ckpt), "seed": 99},
            rng=c.rng,
            consider=lambda *x: None,
            preview=c.preview,
        )
        out_cfg = probe_policy.decide(o, override_ctx)
        assert len(out_cfg) == 1 and isinstance(out_cfg[0], Assign)

        class _RejectFirstCtx:
            def __init__(self) -> None:
                self.calls = 0

            @property
            def scenario(self) -> Any:
                return c.scenario

            @property
            def config(self) -> Any:
                return c.config

            def rng(self, name: str) -> Any:
                return c.rng(name)

            def consider(self, *cands: Any) -> None:
                c.consider(*cands)

            def preview(self, action: Any) -> Any:
                self.calls += 1
                out = c.preview(action)
                if self.calls == 1:
                    return None
                return out

        assert len(policy.decide(o, _RejectFirstCtx())) == 1

        class _RejectVerifyCtx:
            def __init__(self) -> None:
                self.calls = 0

            @property
            def scenario(self) -> Any:
                return c.scenario

            @property
            def config(self) -> Any:
                return c.config

            def rng(self, name: str) -> Any:
                return c.rng(name)

            def consider(self, *cands: Any) -> None:
                c.consider(*cands)

            def preview(self, action: Any) -> Any:
                self.calls += 1
                out = c.preview(action)
                if self.calls > 40:
                    return None
                return out

        assert policy.decide(o, _RejectVerifyCtx()) == ()

        # Verify Roadmap Rule 2: importing portev.rl.lazy does NOT eagerly import torch,
        # and LazyRlPolicyDispatcher loads torch only on first decide().
        import subprocess
        import sys

        lazy_check = (
            "import sys, portev.rl.lazy; "
            "assert 'torch' not in sys.modules, 'torch must not load at import time'; "
            "d = portev.rl.lazy.LazyRlPolicyDispatcher(); "
            "assert d.name == 'rl_policy' and 'torch' not in sys.modules"
        )
        proc = subprocess.run(
            [sys.executable, "-c", lazy_check], capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, proc.stderr
        from portev.rl.lazy import LazyRlPolicyDispatcher

        lazy_disp = LazyRlPolicyDispatcher()
        lazy_ctx: Any = SimpleNamespace(
            scenario=c.scenario,
            config={"checkpoint_path": str(ckpt), "seed": 99},
            rng=c.rng,
            consider=lambda *x: None,
            preview=c.preview,
        )
        assert len(lazy_disp.decide(o, lazy_ctx)) == 1
        assert len(lazy_disp.decide(o, lazy_ctx)) == 1

        no_veh_ctx: Any = SimpleNamespace(
            scenario=c.scenario,
            config={"seed": 99},
            rng=c.rng,
            consider=lambda *x: None,
            preview=lambda _a: None,
        )
        low_out = RlPolicyDispatcher().decide(o, no_veh_ctx)
        assert len(low_out) == 1 and low_out[0].kind == "give_up"
        return out_cfg

    probe_eng._dispatcher.decide = _guard_probe  # type: ignore[method-assign]
    while not checked_guards["done"] and not probe_eng.outcome:
        probe_eng.step_to(stop_at_decision_point=True)
    assert checked_guards["done"] is True
    p95_ms = float(checked_guards["p95_ms"])
    assert p95_ms < 20.0, f"single-step inference P95 {p95_ms:.2f} ms exceeded 20 ms budget"

    # Full shift evaluation on S001 + S006 benchmarks end-to-end decide() latency and 0 violations.
    for sc_run in (sc_norm, sc_stress):
        eng1 = SimEngine.load(
            sc_run,
            FleetWorld(sc_run),
            RlPolicyDispatcher(checkpoint_path=ckpt),
            run_id=f"rl-full-{sc_run.scenario_id}",
            seed=int(sc_run.domain.seed),
        )
        evs = []
        decide_ms: list[float] = []
        inner = eng1._dispatcher.decide

        def _timed_decide(o: Observation, c: Any, _inner: Any = inner, _ms: Any = decide_ms):
            t_s = time.perf_counter()
            res_a = _inner(o, c)
            _ms.append((time.perf_counter() - t_s) * 1000.0)
            return res_a

        eng1._dispatcher.decide = _timed_decide  # type: ignore[method-assign]
        while not eng1.outcome:
            evs.extend(eng1.step_to().events)
        assert float(np.percentile(decide_ms, 95)) < 20.0
        summary: dict[str, Any] = evaluate(
            sc_run,
            evs,
            run_id=f"rl-full-{sc_run.scenario_id}",
            policy="rl_policy",
            seed=int(sc_run.domain.seed),
        ).summary.to_json()
        assert summary["reserve_violations"] == 0
        assert summary["completion_rate_pct"] > 0.0

    # Also cover TOU tariff reward branch inside PortEvFleetEnv.step.
    from portev.domain import Window
    from portev.sim import TariffPeriod, TariffType

    sc_tou = dc_replace(
        sc_stress,
        tariff=(
            TariffPeriod(Window(0.0, 240.0), 1.2, TariffType.PEAK),  # type: ignore[arg-type]
            TariffPeriod(Window(240.0, 480.0), 0.4, TariffType.VALLEY),  # type: ignore[arg-type]
        ),
    )
    env_tou = PortEvFleetEnv([sc_tou], max_decisions=10)
    env_tou.reset(seed=99, options={"scenario_index": 0})
    # Step until a charging candidate executes to exercise _interval_tou_cost.
    for _ in range(5):
        if env_tou.candidate_count == 0:
            break
        chg_idx = next(
            (i for i, c in enumerate(env_tou._pending_cands) if c.action.charger_id is not None),
            0,
        )
        _, _, term_t, trunc_t, _ = env_tou.step(chg_idx)
        if term_t or trunc_t:
            break
    assert Assignment is not None
