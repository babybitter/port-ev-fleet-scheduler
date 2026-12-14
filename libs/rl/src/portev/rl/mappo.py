# Provenance: Parameter-shared actor + centralized critic MAPPO structure inspired by
#   `优秀开源项目/MutiRLScheduler/reinforcement_learning/mappo/`, simplified to a
#   shared MLP + Transformer encoder (without torch-geometric) per Roadmap section 4.
"""MAPPO neural policy (shared MLP + Transformer actor, centralized critic) and checkpoint I/O."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn

from portev.rl.encoder import CANDIDATE_FEATS, OBS_DIM, OBS_SCHEMA_VERSION


@dataclass(frozen=True, slots=True)
class MappoConfig:
    """Hyperparameters defining the MAPPO actor-critic architecture."""

    obs_dim: int = OBS_DIM
    cand_dim: int = CANDIDATE_FEATS
    d_model: int = 32
    nhead: int = 4
    num_layers: int = 1
    dim_feedforward: int = 64
    dropout: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "obs_dim": self.obs_dim,
            "cand_dim": self.cand_dim,
            "d_model": self.d_model,
            "nhead": self.nhead,
            "num_layers": self.num_layers,
            "dim_feedforward": self.dim_feedforward,
            "dropout": self.dropout,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> MappoConfig:
        return cls(
            obs_dim=int(raw.get("obs_dim", OBS_DIM)),
            cand_dim=int(raw.get("cand_dim", CANDIDATE_FEATS)),
            d_model=int(raw.get("d_model", 32)),
            nhead=int(raw.get("nhead", 4)),
            num_layers=int(raw.get("num_layers", 1)),
            dim_feedforward=int(raw.get("dim_feedforward", 64)),
            dropout=float(raw.get("dropout", 0.0)),
        )


class MappoActorEncoder(nn.Module):
    """Shared MLP + Transformer encoder scoring variable-size candidate actions."""

    def __init__(self, cfg: MappoConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self.obs_mlp = nn.Sequential(
            nn.Linear(cfg.obs_dim, cfg.d_model * 2),
            nn.Tanh(),
            nn.Linear(cfg.d_model * 2, cfg.d_model),
            nn.Tanh(),
        )
        # Lightweight 4-token projection fed through a TransformerEncoder for sub-ms CPU cost.
        self.token_proj = nn.Linear(cfg.obs_dim, cfg.d_model)
        enc_layer = nn.TransformerEncoderLayer(
            d_model=cfg.d_model,
            nhead=cfg.nhead,
            dim_feedforward=cfg.dim_feedforward,
            dropout=cfg.dropout,
            batch_first=True,
            norm_first=True,
        )
        self.transformer = nn.TransformerEncoder(
            enc_layer, num_layers=cfg.num_layers, enable_nested_tensor=False
        )
        self.fuse = nn.Linear(cfg.d_model * 2, cfg.d_model)

        self.cand_mlp = nn.Sequential(
            nn.Linear(cfg.cand_dim, cfg.d_model),
            nn.Tanh(),
            nn.Linear(cfg.d_model, cfg.d_model),
            nn.Tanh(),
        )
        self.score_head = nn.Linear(cfg.d_model, 1)

    def forward(
        self,
        obs_vec: torch.Tensor,
        cand_feats: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        """Compute candidate logits of shape ``(B, K)`` or ``(K,)``."""
        squeeze = obs_vec.ndim == 1
        if squeeze:
            obs_vec = obs_vec.unsqueeze(0)
            cand_feats = cand_feats.unsqueeze(0)
            if mask is not None:
                mask = mask.unsqueeze(0)

        # Build 4 summary tokens (batch, 4, obs_dim) from fixed obs_vec slices.
        bsz = obs_vec.shape[0]
        tokens = obs_vec.unsqueeze(1).expand(bsz, 4, obs_vec.shape[-1])
        trans_out = self.transformer(self.token_proj(tokens)).mean(dim=1)
        state_h = self.fuse(torch.cat([self.obs_mlp(obs_vec), trans_out], dim=-1))

        cand_h = self.cand_mlp(cand_feats)
        joint = torch.tanh(cand_h + state_h.unsqueeze(1))
        logits = self.score_head(joint).squeeze(-1)
        if mask is not None:
            logits = logits.masked_fill(~mask.bool(), -1e9)
        return logits.squeeze(0) if squeeze else logits


class MappoNetwork(nn.Module):
    """Shared MAPPO actor + centralized value critic."""

    def __init__(self, cfg: MappoConfig = MappoConfig()) -> None:
        super().__init__()
        self.cfg = cfg
        self.actor = MappoActorEncoder(cfg)
        self.critic = nn.Sequential(
            nn.Linear(cfg.obs_dim, cfg.d_model * 2),
            nn.Tanh(),
            nn.Linear(cfg.d_model * 2, cfg.d_model),
            nn.Tanh(),
            nn.Linear(cfg.d_model, 1),
        )

    def logits(
        self,
        obs_vec: torch.Tensor,
        cand_feats: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> torch.Tensor:
        return self.actor(obs_vec, cand_feats, mask)

    def value(self, obs_vec: torch.Tensor) -> torch.Tensor:
        return self.critic(obs_vec).squeeze(-1)

    @torch.no_grad()
    def score_candidates(
        self,
        obs_vec: Any,
        cand_feats: Any,
        mask: Any | None = None,
    ) -> Any:
        """Fast no-grad CPU forward pass returning raw float32 numpy logits."""
        was_training = self.training
        if was_training:
            self.eval()
        obs_t = torch.as_tensor(obs_vec, dtype=torch.float32)
        cand_t = torch.as_tensor(cand_feats, dtype=torch.float32)
        mask_t = None if mask is None else torch.as_tensor(mask, dtype=torch.bool)
        out = self.actor(obs_t, cand_t, mask_t)
        if was_training:
            self.train()
        return out.cpu().numpy()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a checkpoint file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def save_checkpoint(
    path: Path,
    model: MappoNetwork,
    *,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Save MAPPO weights + config JSON sidecar and return a deterministic SHA-256 hash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    torch.save(model.state_dict(), buf)
    buf.seek(0)
    # Normalize ZIP entry timestamps so identical weights always yield the same SHA-256.
    with zipfile.ZipFile(buf, "r") as zin, zipfile.ZipFile(path, "w") as zout:
        for item in zin.infolist():
            info = zipfile.ZipInfo(filename=item.filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            zout.writestr(info, zin.read(item.filename))
    sidecar = path.with_suffix(path.suffix + ".json")
    payload = {
        "obs_schema_version": OBS_SCHEMA_VERSION,
        "config": model.cfg.to_dict(),
        "metadata": dict(metadata or {}),
    }
    sidecar.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sha256_file(path)


def load_checkpoint(
    path: Path,
    *,
    expected_obs_schema: str = OBS_SCHEMA_VERSION,
) -> tuple[MappoNetwork, dict[str, Any]]:
    """Load MAPPO weights from ``path`` (verifying sidecar schema when present)."""
    sidecar = path.with_suffix(path.suffix + ".json")
    meta: dict[str, Any] = {}
    cfg = MappoConfig()
    if sidecar.exists():
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        schema = str(raw.get("obs_schema_version", OBS_SCHEMA_VERSION))
        if schema != expected_obs_schema:
            raise ValueError(
                f"checkpoint obs_schema_version {schema!r} != expected {expected_obs_schema!r}"
            )
        cfg = MappoConfig.from_dict(raw.get("config", {}))
        meta = dict(raw.get("metadata", {}))
    model = MappoNetwork(cfg)
    state = torch.load(path, map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    model.eval()
    return model, meta


def count_parameters(model: nn.Module) -> int:
    """Return total number of trainable parameters in ``model``."""
    return sum(p.numel() for p in model.parameters() if p.requires_grad)
