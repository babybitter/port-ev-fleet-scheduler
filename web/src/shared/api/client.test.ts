import { afterEach, beforeEach, describe, expect, expectTypeOf, it, vi } from "vitest";

import { json, OPERATOR, refused, stubApi } from "@/test/api";

import {
  advanceRun,
  ApiError,
  createConfig,
  createEvaluation,
  createRun,
  decideRunPlan,
  endSession,
  evaluationExportUrl,
  forgetSession,
  importChargersCsv,
  listChargingAlgorithms,
  listConfigs,
  listEvaluations,
  listRuns,
  listScenarios,
  NOT_OF_THE_CONTRACT,
  openSession,
  optimizeCharging,
  proposeRunPlan,
  readCapabilities,
  readChargingJob,
  readCommand,
  readConfig,
  readEvaluation,
  readJob,
  readRun,
  readRunAudit,
  readRunDecisions,
  readRunEvents,
  readRunKpi,
  readRunPlans,
  readRunSnapshot,
  readRunState,
  readScenario,
  retryJob,
  sendCommand,
  snapshotRun,
  UNREACHABLE,
  validateChargingPlan,
} from "./client";
import type { Command } from "./generated/command.v1";
import { commandExamples } from "./generated/examples";
import type { Session } from "./generated/session.v1";

const ASKED = { command_id: "CMD-0042", expected_revision: 1841, action: "run.pause" };

describe("the client of the API", () => {
  let calls: Request[];

  beforeEach(() => {
    forgetSession();
    // The API answers a session with a session, and everything else here with a receipt.
    calls = stubApi((request) =>
      new URL(request.url).pathname === "/api/v1/session" ? json(OPERATOR) : json(commandExamples),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("carries the token of the session with every change, and with no read", async () => {
    await openSession();
    await sendCommand("RUN-7F3A", ASKED);
    await readCommand("CMD-0042");

    // The address is read against that of the page, as in a browser.
    expect(calls.map((call) => [call.method, new URL(call.url).pathname])).toEqual([
      ["POST", "/api/v1/session"],
      ["POST", "/api/v1/runs/RUN-7F3A/commands"],
      ["GET", "/api/v1/commands/CMD-0042"],
    ]);
    expect(await calls[0]?.json()).toEqual({});
    expect(calls[0]?.headers.get("X-CSRF-Token")).toBeNull();
    expect(await calls[1]?.json()).toEqual(ASKED);
    expect(calls[1]?.headers.get("content-type")).toBe("application/json");
    expect(calls[1]?.headers.get("X-CSRF-Token")).toBe(OPERATOR.csrf_token);
    expect(calls[2]?.headers.get("X-CSRF-Token")).toBeNull();
  });

  it("gives back what the API answered, typed by the contract", async () => {
    expectTypeOf(openSession()).resolves.toEqualTypeOf<Session>();
    const receipt = await sendCommand("RUN-7F3A", ASKED);
    expectTypeOf(receipt).toEqualTypeOf<Command>();
    expect(receipt.status).toBe("acknowledged");
    expect(receipt.revision).toBe(1842);
  });

  it("forgets the token when the session is ended, but not before the API is told", async () => {
    await openSession();
    calls = stubApi();
    await endSession();
    await sendCommand("RUN-7F3A", ASKED);

    const ended = calls.findIndex((call) => call.method === "DELETE");
    expect(calls[ended]?.headers.get("X-CSRF-Token")).toBe(OPERATOR.csrf_token);
    expect(calls[ended + 1]?.headers.get("X-CSRF-Token")).toBeNull();
  });

  it("throws an error of the contract when the API refuses, with what to quote", async () => {
    await openSession();
    calls = stubApi(() =>
      refused(
        "conflict",
        "The command id 'CMD-0042' was sent before for a different command.",
        409,
      ),
    );

    const failure = await sendCommand("RUN-7F3A", ASKED).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    const error = failure as ApiError;
    expect([error.status, error.code, error.requestId, error.needsSession]).toEqual([
      409,
      "conflict",
      "7f3a9c2e1b4d4a0f",
      false,
    ]);
    expect(error.message).toBe(
      "The command id 'CMD-0042' was sent before for a different command.",
    );
  });

  it("says which fields were wrong when the request did not fit", async () => {
    calls = stubApi(() =>
      json(
        {
          error: {
            code: "validation_error",
            message: "The request does not fit what the route asks for.",
            details: [
              { field: "expected_revision", message: "Input should be greater than or equal to 0" },
            ],
            request_id: "f9da129968b0db16",
          },
        },
        422,
      ),
    );

    const failure = await sendCommand("RUN-7F3A", ASKED).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    expect((failure as ApiError).fieldErrors()).toEqual({
      expected_revision: "Input should be greater than or equal to 0",
    });
  });

  it("knows a refusal for want of a session", async () => {
    calls = stubApi(() =>
      refused("session_required", "A request that changes something needs a session.", 401),
    );

    const failure = await sendCommand("RUN-7F3A", ASKED).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    expect((failure as ApiError).needsSession).toBe(true);
  });

  it("throws too when the body is not of the contract, saying the status", async () => {
    calls = stubApi(
      () =>
        new Response("<html>502 Bad Gateway</html>", {
          status: 502,
          headers: { "x-request-id": "from-nginx" },
        }),
    );

    const failure = await openSession().catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    const error = failure as ApiError;
    expect([error.status, error.code, error.requestId]).toEqual([
      502,
      NOT_OF_THE_CONTRACT,
      "from-nginx",
    ]);
    expect(error.message).toContain("502");
  });

  it("throws when the API cannot be reached, keeping what went wrong", async () => {
    const cause = new TypeError("Failed to fetch");
    calls = stubApi(() => Promise.reject(cause));

    const failure = await openSession().catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(ApiError);
    const error = failure as ApiError;
    expect([error.status, error.code, error.cause]).toEqual([0, UNREACHABLE, cause]);
  });

  it("reads run metadata, event pages and snapshots with query parameters", async () => {
    calls = stubApi((request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/runs") {
        return json([
          {
            run_id: "RUN-1",
            scenario_id: "S003",
            load_regime: "normal",
            policy: "rolling_heuristic",
            policy_version: "1.0.0",
            config_version_id: null,
            seed: 1,
            status: "running",
            outcome: null,
            sim_time_min: 12,
            shift_length_min: 480,
            last_event_seq: 10,
            running: true,
            revision: 1,
            job: null,
            worker: { state: "idle", pid: 100, heartbeat_ms: 10 },
          },
        ]);
      }
      if (url.pathname.endsWith("/events")) {
        return json({ run_id: "RUN-1", after_seq: 10, last_seq: 10, events: [] });
      }
      if (url.pathname.endsWith("/snapshots")) {
        return json({
          run_id: "RUN-1",
          snapshot_seq: 1,
          sim_time_min: 12,
          last_event_seq: 10,
          state: {},
        });
      }
      return json({
        run_id: "RUN-1",
        scenario_id: "S003",
        load_regime: "normal",
        policy: "rolling_heuristic",
        policy_version: "1.0.0",
        config_version_id: null,
        seed: 1,
        status: "running",
        outcome: null,
        sim_time_min: 12,
        shift_length_min: 480,
        last_event_seq: 10,
        running: true,
        revision: 1,
        job: null,
        worker: { state: "idle", pid: 100, heartbeat_ms: 10 },
      });
    });

    const run = await readRun("RUN-1");
    const runsList = await listRuns({ scenarioId: "S003", limit: 20 });
    const allRuns = await listRuns();
    const page = await readRunEvents("RUN-1", 10, 200);
    const snapByTime = await readRunSnapshot("RUN-1", { atMin: 12 });
    const snapLatest = await readRunSnapshot("RUN-1");

    expect(run.run_id).toBe("RUN-1");
    expect(runsList).toHaveLength(1);
    expect(allRuns).toHaveLength(1);
    expect(page.after_seq).toBe(10);
    expect(snapByTime.snapshot_seq).toBe(1);
    expect(snapLatest.last_event_seq).toBe(10);
    expect(calls.map((c) => new URL(c.url).pathname + new URL(c.url).search)).toEqual([
      "/api/v1/runs/RUN-1",
      "/api/v1/runs?scenario_id=S003&limit=20",
      "/api/v1/runs",
      "/api/v1/runs/RUN-1/events?after_seq=10&limit=200",
      "/api/v1/runs/RUN-1/snapshots?at_min=12",
      "/api/v1/runs/RUN-1/snapshots",
    ]);
  });

  it("calls capabilities, scenario, run control, kpi, decisions, and state read-model endpoints", async () => {
    await openSession();
    calls = stubApi((request) => {
      const p = new URL(request.url).pathname;
      if (p === "/api/v1/capabilities") return json({ policies: [] });
      if (p === "/api/v1/scenarios") return json([{ scenario_id: "S001" }]);
      if (p === "/api/v1/scenarios/S001") return json({ scenario_id: "S001" });
      if (
        p === "/api/v1/runs" ||
        p.endsWith("/advance") ||
        p.endsWith("/snapshot") ||
        p.endsWith("/retry")
      ) {
        return json({ run_id: "R1", job_id: "J1" });
      }
      if (p === "/api/v1/jobs/J1") return json({ job_id: "J1", status: "completed" });
      if (p.endsWith("/kpi")) return json({ run_id: "R1", summary: {} });
      if (p.endsWith("/decisions"))
        return json({ run_id: "R1", total: 0, offset: 0, limit: 20, items: [] });
      return json({
        run_id: "R1",
        vehicles: [],
        tasks: [],
        reservations: [],
        charge_sessions: [],
        soc_log: [],
      });
    });

    await readCapabilities();
    await listScenarios("stress");
    await listScenarios();
    await readScenario("S001", "CFG-1");
    await readScenario("S001");
    await createRun({ scenario_id: "S001", policy: "rolling_heuristic", seed: 42 });
    await advanceRun("R1", { to_min: 120 });
    await advanceRun("R1");
    await snapshotRun("R1");
    await readJob("J1");
    await retryJob("J1");
    await readRunKpi("R1");
    await readRunDecisions("R1", {
      offset: 0,
      limit: 20,
      trigger: "task.released",
      vehicleId: "V01",
      taskId: "T001",
      order: "desc",
    });
    await readRunDecisions("R1");
    await readRunState("R1");
    await readRunPlans("R1");
    await proposeRunPlan("R1");
    await decideRunPlan("R1", "P1", { action: "approve", expected_revision: 0, reason: "ok" });
    await readRunAudit("R1", 50);
    await listConfigs();
    await readConfig("CFG-1");
    await createConfig({
      shift_length_min: 480,
      stations: [],
      chargers: [],
      tariff: [],
      weights: {
        tardiness: 1,
        queue_wait: 1,
        energy: 1,
        unfinished: 1,
        reserve_penalty: 1,
        energy_cost: 1,
        peak_power: 1,
        plan_deviation: 1,
      },
    });
    await importChargersCsv(
      "charger_id,station_id,node_id,power_kw,available_from_min,available_to_min\n",
    );

    expect(calls.map((c) => new URL(c.url).pathname + new URL(c.url).search)).toEqual([
      "/api/v1/capabilities",
      "/api/v1/scenarios?load_regime=stress",
      "/api/v1/scenarios",
      "/api/v1/scenarios/S001?config_version_id=CFG-1",
      "/api/v1/scenarios/S001",
      "/api/v1/runs",
      "/api/v1/runs/R1/advance",
      "/api/v1/runs/R1/advance",
      "/api/v1/runs/R1/snapshot",
      "/api/v1/jobs/J1",
      "/api/v1/jobs/J1/retry",
      "/api/v1/runs/R1/kpi",
      "/api/v1/runs/R1/decisions?offset=0&limit=20&trigger=task.released&vehicle_id=V01&task_id=T001&order=desc",
      "/api/v1/runs/R1/decisions",
      "/api/v1/runs/R1/state",
      "/api/v1/runs/R1/plans",
      "/api/v1/runs/R1/plans",
      "/api/v1/runs/R1/plans/P1/decision",
      "/api/v1/runs/R1/audit?limit=50",
      "/api/v1/configs?limit=50",
      "/api/v1/configs/CFG-1",
      "/api/v1/configs",
      "/api/v1/configs/import-csv",
    ]);
  });

  it("calls charging algorithm, sync/async optimize, job poll, and validate routes", async () => {
    const sampleProblem = {
      request_id: "REQ-1",
      scenario_id: "S001",
      horizon: { start_min: 0, end_min: 480, slot_min: 5 },
      vehicles: [],
      chargers: [],
      station: { station_id: "ST01", max_power_kw: 180 },
      tariff: [],
      options: { algorithm: "heuristic" as const, time_limit_ms: 1000 },
    };
    const samplePlan = {
      request_id: "REQ-1",
      status: "optimal" as const,
      algorithm: { name: "heuristic", version: "1.0.0", config_hash: "abc", fallback_from: null },
      solver: null,
      sessions: [],
      rejected: [],
      station_load: [],
      metrics: {
        total_energy_kwh: 0,
        energy_cost: 0,
        peak_power_kw: 0,
        total_wait_min: 0,
        reserve_violations: 0,
      },
    };

    calls = stubApi((request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/charging/algorithms") {
        return json({
          default_algorithm: "auto",
          fallback_chain: ["cpsat", "heuristic"],
          algorithms: [],
        });
      }
      if (url.pathname === "/api/v1/charging/optimize") {
        if (url.searchParams.get("async_mode") === "true") {
          return json({ job_id: "CHG-1", request_id: "REQ-1", status: "queued" }, 202);
        }
        return json(samplePlan, 200);
      }
      if (url.pathname === "/api/v1/charging/jobs/CHG-1") {
        return json({
          job_id: "CHG-1",
          request_id: "REQ-1",
          status: "completed",
          plan: samplePlan,
          error: null,
          created_at: "2026-12-15T00:00:00Z",
          started_at: "2026-12-15T00:00:00Z",
          finished_at: "2026-12-15T00:00:01Z",
        });
      }
      return json({
        valid: true,
        violations: [],
        reserve_violations: 0,
        metrics: samplePlan.metrics,
      });
    });

    const algos = await listChargingAlgorithms();
    const syncRes = await optimizeCharging(sampleProblem);
    const asyncRes = await optimizeCharging(sampleProblem, { asyncMode: true });
    const jobRes = await readChargingJob("CHG-1");
    const valRes = await validateChargingPlan(sampleProblem, samplePlan);

    expect(algos.default_algorithm).toBe("auto");
    expect(syncRes.kind).toBe("plan");
    expect(asyncRes.kind).toBe("accepted");
    expect(jobRes.status).toBe("completed");
    expect(valRes.valid).toBe(true);
    expect(calls.map((c) => new URL(c.url).pathname + new URL(c.url).search)).toEqual([
      "/api/v1/charging/algorithms",
      "/api/v1/charging/optimize",
      "/api/v1/charging/optimize?async_mode=true",
      "/api/v1/charging/jobs/CHG-1",
      "/api/v1/charging/validate",
    ]);
  });

  it("calls evaluation list, create, read, and export URL helpers", async () => {
    calls = stubApi((request) => {
      const url = new URL(request.url);
      if (url.pathname === "/api/v1/evaluations" && request.method === "POST") {
        return json({ job_id: "EV-1", suite: "s1", status: "queued", total_trials: 2 }, 202);
      }
      if (url.pathname === "/api/v1/evaluations/EV-1") {
        return json({
          job_id: "EV-1",
          suite: "s1",
          status: "completed",
          seeds: [42],
          policies: ["fcfs_baseline"],
          scenario_ids: ["S001"],
          lease_until: null,
          progress: { total_trials: 1, completed_trials: 1, pending_trials: 0, progress_pct: 100 },
          report: null,
        });
      }
      return json([]);
    });

    const list = await listEvaluations(20);
    const created = await createEvaluation({
      suite: "s1",
      scenario_ids: ["S001"],
      policies: ["fcfs_baseline"],
      workers: 2,
    });
    const detail = await readEvaluation("EV-1");
    const url = evaluationExportUrl("EV-1", "markdown");

    expect(list).toEqual([]);
    expect(created.job_id).toBe("EV-1");
    expect(detail.status).toBe("completed");
    expect(url).toBe("/api/v1/evaluations/EV-1/export?format=markdown");
    expect(calls.map((c) => new URL(c.url).pathname + new URL(c.url).search)).toEqual([
      "/api/v1/evaluations?limit=20",
      "/api/v1/evaluations",
      "/api/v1/evaluations/EV-1",
    ]);
  });
});
