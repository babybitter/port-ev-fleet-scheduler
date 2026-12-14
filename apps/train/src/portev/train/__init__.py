"""Offline MAPPO training entry point."""

from __future__ import annotations

from portev.train.cli import DEFAULT_WEIGHTS_DIR, build_parser, main, run_training

__all__ = ["DEFAULT_WEIGHTS_DIR", "build_parser", "main", "run_training"]
