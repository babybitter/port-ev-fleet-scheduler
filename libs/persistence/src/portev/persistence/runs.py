"""Runs of the simulation: asked for by a client, kept in ``sim_run``, and read back.

Asking for a run computes nothing (the first rule of the roadmap). The API
assembles the scenario from the master data, hashes what the run is started
from, keeps the run as created, and queues the job that starts it; the job
carries the policy, the configuration and the seed to a worker.
"""

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, insert, select

from portev.contracts import RunRequest
from portev.persistence import jobs, scenarios
from portev.persistence.runtime import SimRun

type Row = Mapping[str, Any]


class NoSuchScenario(LookupError):
    """The master data has no scenario with this identifier."""


class NoSuchConfigVersion(LookupError):
    """There is no configuration version with this identifier."""


@dataclass(frozen=True, slots=True)
class Asked:
    """A run that was asked for: its number, and the job that is to start it."""

    run_id: str
    job_id: str


def new_id() -> str:
    """A number for a run that no other run has."""
    return "R-" + uuid.uuid4().hex[:12].upper()


def input_hash(
    scenario: Mapping[str, Any],
    *,
    policy: str,
    seed: int,
    config: Mapping[str, Any] | None,
) -> str:
    """SHA-256 of what a run is started from: its scenario, policy, seed and configuration.

    Two runs with the same hash were given the same input; whether they come
    out alike is then down to the code, which the run keeps a fingerprint of
    apart.
    """
    said = json.dumps(
        {"scenario": scenario, "policy": policy, "seed": seed, "config": config},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(said.encode()).hexdigest()


def ask(
    connection: Connection,
    request: RunRequest,
    *,
    policy_version: str,
    code_fingerprint: str,
) -> Asked:
    """Keep a run asked for by `request`, and queue the job that starts it.

    The scenario is read and checked here, so that what is refused is refused
    when it is asked for and not when a worker gets to it. The fingerprint is
    that of the code the workers compute with, as a worker told it.

    The caller owns the transaction.
    """
    config = None
    if request.config_version_id is not None:
        config = scenarios.config_of(connection, request.config_version_id)
        if config is None:
            raise NoSuchConfigVersion(request.config_version_id)
    scenario = scenarios.scenario_of(
        connection, request.scenario_id, config_version_id=request.config_version_id
    )
    if scenario is None:
        raise NoSuchScenario(request.scenario_id)
    run_id = new_id()
    connection.execute(
        insert(SimRun).values(
            run_id=run_id,
            scenario_id=request.scenario_id,
            parent_run_id=None,
            policy_id=request.policy,
            algorithm_version=policy_version,
            config_version_id=request.config_version_id,
            seed=request.seed,
            status="created",
            sim_time_min=0.0,
            revision=0,
            speed=1.0,
            running=False,
            input_hash=input_hash(
                scenario, policy=request.policy, seed=request.seed, config=config
            ),
            code_fingerprint=code_fingerprint,
        )
    )
    queued = jobs.enqueue(
        connection,
        run_id=run_id,
        op="run.start",
        args={"policy": request.policy, "config": config, "seed": request.seed},
    )
    return Asked(run_id, queued.job_id)


def row_of(connection: Connection, run_id: str) -> Row | None:
    """The run with this number as it stands; None when there is none."""
    found = connection.execute(select(SimRun).where(SimRun.run_id == run_id)).mappings().first()
    return dict(found) if found is not None else None
