"""Background job scheduler and command handlers driving simulation runs.

The API does not run simulations on request threads. Write routes and the
``disturbance.inject`` / ``observation.ingest`` / ``run.cancel`` command
handlers only enqueue rows in ``sim_job`` (or record source-level duplicates
in ``observation_receipt``). :class:`JobLoop` claims queued jobs up to
``max_workers`` at a time (at most one driving job per run), leases workers from
:class:`WorkerPool`, keeps each returned batch atomically in PostgreSQL,
acknowledges kept batches to release worker backpressure, and forwards control
jobs mid-advance.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, select, update

from portev.api.settings import Settings
from portev.api.workers import EOF, TIMEOUT, PoolExhaustedError, WorkerHandle, WorkerPool
from portev.contracts import (
    Batch,
    BatchAck,
    Disturbance,
    Refused,
    RunAdvance,
    RunCancel,
    RunInject,
    RunLoad,
    RunObserve,
    RunSnapshot,
)
from portev.persistence import batches, jobs, receipts, runs, scenarios
from portev.persistence.batches import BatchRefused, Ending
from portev.persistence.commands import CommandRejected, Handler, QueuedCommand
from portev.persistence.jobs import Claimed
from portev.persistence.runtime import SimJob, SimRun, SimSnapshot
from portev.worker import protocol

LOG = logging.getLogger("portev.api")

_CONTROL_POLL_S = 0.05
_JOIN_WAIT_S = 5.0


def _deliver_inject(connection: Connection, command: QueuedCommand) -> Mapping[str, Any]:
    """Validate disturbance payload and enqueue a ``run.inject`` worker job."""
    try:
        disturbance = Disturbance.model_validate(command.args)
    except ValidationError as exc:
        raise CommandRejected(f"Invalid disturbance args: {exc}") from exc
    jobs.enqueue(
        connection,
        run_id=command.run_id,
        op="run.inject",
        args=disturbance.model_dump(mode="json"),
        command_id=command.command_id,
        job_id=jobs.id_for(command.command_id),
    )
    return {}


def _deliver_cancel(connection: Connection, command: QueuedCommand) -> Mapping[str, Any]:
    """Enqueue a ``run.cancel`` worker job; accepted regardless of run revision."""
    jobs.enqueue(
        connection,
        run_id=command.run_id,
        op="run.cancel",
        args={},
        command_id=command.command_id,
        job_id=jobs.id_for(command.command_id),
    )
    return {}


def _normalize_observation(args: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize an incoming ``observation.ingest`` payload."""
    source_raw = args.get("source")
    event_id_raw = args.get("event_id")
    entity_type_raw = args.get("entity_type")
    entity_id_raw = args.get("entity_id")
    field_raw = args.get("field") if args.get("field") is not None else args.get("field_name")
    checks = {
        "source": source_raw,
        "event_id": event_id_raw,
        "entity_type": entity_type_raw,
        "entity_id": entity_id_raw,
        "field": field_raw,
    }
    for name, value in checks.items():
        if not isinstance(value, str) or not value.strip():
            raise CommandRejected(f"Invalid observation args: {name!r} must be a non-empty string")
    entity_type = str(entity_type_raw).strip()
    if entity_type not in ("vehicle", "charger", "task"):
        raise CommandRejected(f"Invalid observation args: unsupported entity_type {entity_type!r}")
    observed_at_raw = args.get("observed_at_min", 0.0)
    sequence_raw = args.get("sequence", 0)
    if isinstance(observed_at_raw, bool) or isinstance(sequence_raw, bool):
        raise CommandRejected("Invalid observation args: timestamps and sequence must be numeric")
    try:
        observed_at_min = float(0.0 if observed_at_raw is None else observed_at_raw)
        sequence = int(0 if sequence_raw is None else sequence_raw)
    except (TypeError, ValueError) as exc:
        raise CommandRejected(f"Invalid observation args: {exc}") from exc
    if observed_at_min < 0 or sequence < 0:
        raise CommandRejected("Invalid observation args: observed_at_min and sequence must be >= 0")
    return {
        "source": str(source_raw).strip(),
        "event_id": str(event_id_raw).strip(),
        "entity_type": entity_type,
        "entity_id": str(entity_id_raw).strip(),
        "field": str(field_raw).strip(),
        "value": args.get("value"),
        "observed_at_min": observed_at_min,
        "sequence": sequence,
        "fault_type": None if args.get("fault_type") is None else str(args["fault_type"]),
        "case_id": None if args.get("case_id") is None else str(args["case_id"]),
        "injected_value": (
            None if args.get("injected_value") is None else str(args["injected_value"])
        ),
    }


def _deliver_observe(connection: Connection, command: QueuedCommand) -> Mapping[str, Any]:
    """Validate observation payload, deduplicate by source/event_id, or enqueue ``run.observe``."""
    obs = _normalize_observation(command.args)
    prior_receipts = receipts.find_by_source_event(
        connection, command.run_id, obs["source"], obs["event_id"]
    )
    in_flight = connection.execute(
        select(SimJob.job_id)
        .where(
            SimJob.run_id == command.run_id,
            SimJob.op == "run.observe",
            SimJob.command_id != command.command_id,
            SimJob.status.in_(("queued", "running", "completed")),
            SimJob.args["source"].as_string() == obs["source"],
            SimJob.args["event_id"].as_string() == obs["event_id"],
        )
        .limit(1)
    ).first()
    if prior_receipts or in_flight is not None:
        prior_value = prior_receipts[-1]["after_value"] if prior_receipts else None
        receipts.write_receipts(
            connection,
            command.run_id,
            [
                {
                    "source": obs["source"],
                    "event_id": obs["event_id"],
                    "entity_id": obs["entity_id"],
                    "field": obs["field"],
                    "outcome": "duplicate",
                    "before_value": prior_value,
                    "after_value": prior_value,
                }
            ],
        )
        return {"deduplicated": True, "outcome": "duplicate"}

    jobs.enqueue(
        connection,
        run_id=command.run_id,
        op="run.observe",
        args=obs,
        command_id=command.command_id,
        job_id=jobs.id_for(command.command_id),
    )
    return {}


def default_command_handlers() -> dict[str, Handler]:
    """The run commands handled by queueing simulation worker jobs."""
    return {
        "disturbance.inject": Handler(deliver=_deliver_inject, any_revision=False),
        "observation.ingest": Handler(deliver=_deliver_observe, any_revision=False),
        "run.cancel": Handler(deliver=_deliver_cancel, any_revision=True),
    }


class JobLoop:
    """Claims queued ``sim_job`` rows and executes them on supervised workers."""

    def __init__(self, engine: Engine, settings: Settings, pool: WorkerPool) -> None:
        self._engine = engine
        self._settings = settings
        self._pool = pool
        self._wake = threading.Event()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_lock = threading.Lock()
        self._active: dict[str, threading.Thread] = {}

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the scheduling loop without requiring database tables to exist yet.

        Per ADR 0007, the API process starts cleanly against a fresh unmigrated
        database so liveness probes succeed before one-shot migrations run.
        Orphaned ``running`` jobs from a prior API process are abandoned on the
        first successful scheduler tick once the schema is available.
        """
        if self._thread is not None:
            raise RuntimeError("the job scheduler is started already")
        self._stopped.clear()
        self._thread = threading.Thread(target=self._run, name="portev-jobs", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        """Wake the scheduler loop immediately when a new job or command arrives."""
        self._wake.set()

    def stop(self) -> None:
        """Stop claiming new jobs, shut down workers, and join active runner threads."""
        self._stopped.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=_JOIN_WAIT_S)
            self._thread = None
        self._pool.shutdown()
        with self._active_lock:
            threads = list(self._active.values())
        for thread in threads:
            thread.join(timeout=_JOIN_WAIT_S)

    def _run(self) -> None:
        abandoned_checked = False
        while not self._stopped.is_set():
            try:
                if not abandoned_checked:
                    with self._engine.begin() as conn:
                        abandoned = jobs.abandon(conn)
                    abandoned_checked = True
                    if abandoned:
                        LOG.warning(
                            "marked %d orphaned simulation job(s) as abandoned on startup",
                            abandoned,
                        )
                self._pool.reap()
                self._prune_finished()
                launched = self._claim_available()
                if launched:
                    continue
            except Exception:
                LOG.exception("job scheduler tick failed; retrying shortly")
                self._stopped.wait(self._settings.job_poll_interval_s)
                continue
            self._wake.wait(self._settings.job_poll_interval_s)
            self._wake.clear()

    def _prune_finished(self) -> None:
        with self._active_lock:
            done = [run_id for run_id, thread in self._active.items() if not thread.is_alive()]
            for run_id in done:
                self._active.pop(run_id, None)

    def _claim_available(self) -> bool:
        launched = False
        while not self._stopped.is_set():
            with self._active_lock:
                busy = tuple(self._active.keys())
                if len(busy) >= self._settings.max_workers:
                    break
            with self._engine.begin() as conn:
                claimed = jobs.claim(conn, busy=busy)
            if claimed is None:
                break
            thread = threading.Thread(
                target=self._execute_guard,
                args=(claimed,),
                name=f"portev-job-{claimed.job_id}",
                daemon=True,
            )
            with self._active_lock:
                self._active[claimed.run_id] = thread
            thread.start()
            launched = True
        return launched

    def _execute_guard(self, claimed: Claimed) -> None:
        try:
            self._execute_job(claimed)
        except Exception as exc:
            LOG.exception("unhandled exception driving job %s", claimed.job_id)
            if not self._stopped.is_set():
                self._fail_job(claimed.job_id, "worker_died", f"Unexpected error: {exc}")
        finally:
            self.wake()

    def _build_load(self, run_id: str, request_id: str) -> RunLoad | None:
        with self._engine.connect() as conn:
            run = runs.row_of(conn, run_id)
            if run is None:
                return None
            snap = (
                conn.execute(
                    select(SimSnapshot)
                    .where(SimSnapshot.run_id == run_id)
                    .order_by(SimSnapshot.snapshot_seq.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
            scenario = scenarios.scenario_of(
                conn, run["scenario_id"], config_version_id=run["config_version_id"]
            )
            if scenario is None:
                return None
            config = (
                scenarios.config_of(conn, run["config_version_id"])
                if run["config_version_id"] is not None
                else None
            )
        return RunLoad(
            request_id=request_id,
            op="run.load",
            run_id=run_id,
            scenario=scenario,
            policy=run["policy_id"],
            config=config,
            seed=run["seed"],
            state=None if snap is None else snap["state"],
        )

    def _primary_request(self, claimed: Claimed, request_id: str) -> Any:
        if claimed.op == "run.start":
            return RunAdvance(
                request_id=request_id,
                op="run.advance",
                to_min=None,
                time_limit_s=self._settings.default_job_time_limit_s,
            )
        if claimed.op == "run.advance":
            limit = claimed.args.get("time_limit_s")
            if limit is None:
                limit = self._settings.default_job_time_limit_s
            return RunAdvance(
                request_id=request_id,
                op="run.advance",
                to_min=claimed.args.get("to_min"),
                time_limit_s=limit,
            )
        if claimed.op == "run.inject":
            return RunInject(
                request_id=request_id,
                op="run.inject",
                disturbance=dict(claimed.args),
            )
        if claimed.op == "run.observe":
            return RunObserve(
                request_id=request_id,
                op="run.observe",
                observation=dict(claimed.args),
            )
        if claimed.op == "run.cancel":
            return RunCancel(request_id=request_id, op="run.cancel")
        return RunSnapshot(request_id=request_id, op="run.snapshot")

    def _fail_job(self, job_id: str, failure: str, error: str) -> None:
        with self._engine.begin() as conn:
            found = jobs.job(conn, job_id)
            if found is not None and found["status"] == "running":
                jobs.end(conn, job_id, "failed", failure=failure, error=error)
                if found["op"] == "run.start":
                    conn.execute(
                        update(SimRun)
                        .where(SimRun.run_id == found["run_id"], SimRun.status == "created")
                        .values(status="failed")
                    )

    def _fail_open(
        self,
        open_jobs: list[Claimed],
        failure: str,
        error: str,
    ) -> None:
        for item in open_jobs:
            self._fail_job(item.job_id, failure, error)

    def _execute_job(self, claimed: Claimed) -> None:
        evict = False
        kill = False
        handle: WorkerHandle | None = None
        control_jobs: dict[str, Claimed] = {}
        extra_cancels: list[Claimed] = []
        primary_done = False

        try:
            try:
                handle, needs_load = self._pool.acquire_for_run(claimed.run_id)
            except PoolExhaustedError as exc:
                self._fail_job(claimed.job_id, "worker_died", str(exc))
                return

            load_req_id = f"L-{claimed.job_id}"
            if needs_load:
                load_req = self._build_load(claimed.run_id, load_req_id)
                if load_req is None:
                    self._fail_job(
                        claimed.job_id,
                        "refused",
                        f"Run {claimed.run_id} or its scenario could not be loaded.",
                    )
                    evict = True
                    return
                if not handle.send(load_req):
                    self._fail_job(claimed.job_id, "worker_died", "Worker pipe closed on load.")
                    kill = True
                    return

            primary_req_id = f"J-{claimed.job_id}"
            primary_req = self._primary_request(claimed, primary_req_id)
            if not handle.send(primary_req):
                self._fail_job(claimed.job_id, "worker_died", "Worker pipe closed on request.")
                kill = True
                return

            allow_controls = claimed.op == "run.advance"
            cancel_sent = False

            while not self._stopped.is_set():
                if allow_controls and not primary_done and not cancel_sent:
                    now_cancelled, failed_ctrl = self._forward_controls(
                        claimed.run_id, handle, control_jobs, extra_cancels
                    )
                    if now_cancelled:
                        cancel_sent = True
                    if failed_ctrl:
                        kill = True
                        remaining = [claimed] if not primary_done else []
                        remaining.extend(control_jobs.values())
                        remaining.extend(extra_cancels)
                        self._fail_open(remaining, "worker_died", "Worker pipe closed on control.")
                        return

                reply = handle.next_reply(_CONTROL_POLL_S)
                if reply is TIMEOUT:
                    if handle.is_stalled():
                        kill = True
                        remaining = [claimed] if not primary_done else []
                        remaining.extend(control_jobs.values())
                        remaining.extend(extra_cancels)
                        self._fail_open(
                            remaining,
                            "worker_died",
                            "Worker process died or stopped sending heartbeats.",
                        )
                        return
                    continue

                if reply is EOF:
                    if self._stopped.is_set():
                        return
                    kill = True
                    remaining = [claimed] if not primary_done else []
                    remaining.extend(control_jobs.values())
                    remaining.extend(extra_cancels)
                    self._fail_open(
                        remaining,
                        "worker_died",
                        "Worker process terminated unexpectedly.",
                    )
                    return

                if isinstance(reply, Refused):
                    if reply.request_id == load_req_id:
                        evict = True
                        remaining = [claimed] if not primary_done else []
                        remaining.extend(control_jobs.values())
                        remaining.extend(extra_cancels)
                        self._fail_open(remaining, "refused", reply.message)
                        return
                    if reply.request_id == primary_req_id:
                        self._fail_job(claimed.job_id, "refused", reply.message)
                        primary_done = True
                        if reply.code == protocol.RUN_ENDED:
                            evict = True
                        if not control_jobs and not extra_cancels:
                            return
                        continue
                    ctrl = control_jobs.pop(reply.request_id or "", None)
                    if ctrl is not None:
                        self._fail_job(ctrl.job_id, "refused", reply.message)
                        if ctrl.op == "run.cancel" and extra_cancels:
                            self._fail_open(extra_cancels, "refused", reply.message)
                            extra_cancels.clear()
                        if primary_done and not control_jobs:
                            return
                    continue

                if isinstance(reply, Batch):
                    try:
                        done_now, should_evict = self._keep_reply(
                            claimed,
                            primary_req_id,
                            reply,
                            handle,
                            control_jobs,
                            extra_cancels,
                        )
                    except BatchRefused as exc:
                        evict = True
                        remaining = [claimed] if not primary_done else []
                        remaining.extend(control_jobs.values())
                        remaining.extend(extra_cancels)
                        self._fail_open(remaining, "not_kept", str(exc))
                        return
                    if should_evict:
                        evict = True
                    if done_now:
                        primary_done = True
                    if primary_done and not control_jobs and not extra_cancels:
                        return
        finally:
            if handle is not None:
                self._pool.release(claimed.run_id, evict=evict, kill=kill)

    def _forward_controls(
        self,
        run_id: str,
        handle: WorkerHandle,
        control_jobs: dict[str, Claimed],
        extra_cancels: list[Claimed],
    ) -> tuple[bool, bool]:
        """Claim and forward queued control jobs (`run.inject`, `run.observe`, `run.cancel`).

        Returns ``(cancel_sent, pipe_failed)``.
        """
        cancel_sent = False
        with self._engine.begin() as conn:
            while True:
                ctrl = jobs.claim_control(conn, run_id)
                if ctrl is None:
                    break
                ctrl_req_id = f"C-{ctrl.job_id}"
                if ctrl.op == "run.inject":
                    control_jobs[ctrl_req_id] = ctrl
                    ok = handle.send(
                        RunInject(
                            request_id=ctrl_req_id,
                            op="run.inject",
                            disturbance=dict(ctrl.args),
                        )
                    )
                    if not ok:
                        return cancel_sent, True
                elif ctrl.op == "run.observe":
                    control_jobs[ctrl_req_id] = ctrl
                    ok = handle.send(
                        RunObserve(
                            request_id=ctrl_req_id,
                            op="run.observe",
                            observation=dict(ctrl.args),
                        )
                    )
                    if not ok:
                        return cancel_sent, True
                else:
                    if cancel_sent:
                        extra_cancels.append(ctrl)
                    else:
                        cancel_sent = True
                        control_jobs[ctrl_req_id] = ctrl
                        if not handle.send(RunCancel(request_id=ctrl_req_id, op="run.cancel")):
                            return cancel_sent, True
        return cancel_sent, False

    def _keep_reply(
        self,
        claimed: Claimed,
        primary_req_id: str,
        batch: Batch,
        handle: WorkerHandle,
        control_jobs: dict[str, Claimed],
        extra_cancels: list[Claimed],
    ) -> tuple[bool, bool]:
        """Persist one worker ``Batch`` and return ``(primary_done, should_evict)``."""
        primary_done = False
        should_evict = False

        if batch.request_id == primary_req_id:
            if not batch.final:
                with self._engine.begin() as conn:
                    batches.keep(
                        conn,
                        batch,
                        command_id=claimed.command_id,
                        counted_for=(claimed.job_id,),
                    )
                if batch.last_seq is not None:
                    handle.send(
                        BatchAck(
                            request_id=f"A-{batch.last_seq}",
                            op="batch.ack",
                            through_seq=batch.last_seq,
                        )
                    )
                return False, False

            if batch.stop == protocol.TIMED_OUT:
                ending: dict[str, Ending] = {
                    claimed.job_id: (
                        "failed",
                        "timeout",
                        f"Job {claimed.job_id} exceeded its time limit.",
                    )
                }
                counted = (claimed.job_id,) if batch.events else ()
            elif batch.stop == protocol.CANCELLED:
                ending = {claimed.job_id: ("cancelled", None, None)}
                counted = ()
            else:
                ending = {claimed.job_id: ("completed", None, None)}
                counted = (claimed.job_id,) if claimed.op in ("run.start", "run.advance") else ()

            with self._engine.begin() as conn:
                batches.keep(
                    conn,
                    batch,
                    command_id=claimed.command_id,
                    counted_for=counted,
                    ending=ending,
                )
            primary_done = True
            should_evict = batch.outcome is not None
            return primary_done, should_evict

        ctrl = control_jobs.pop(batch.request_id, None) if batch.request_id else None
        if ctrl is not None:
            ending = {ctrl.job_id: ("completed", None, None)}
            if ctrl.op == "run.cancel":
                for extra in extra_cancels:
                    ending[extra.job_id] = ("completed", None, None)
                extra_cancels.clear()
                should_evict = True
            with self._engine.begin() as conn:
                batches.keep(
                    conn,
                    batch,
                    command_id=ctrl.command_id,
                    counted_for=(),
                    ending=ending,
                )
            return False, should_evict

        return False, False
