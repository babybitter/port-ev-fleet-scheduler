import { describe, expect, it } from "vitest";
import type { ChargingPlan } from "./generated/charging-plan.v1";
import type { ChargingProblem } from "./generated/charging-problem.v1";
import type { CommandRequest } from "./generated/command-request.v1";
import type { Command } from "./generated/command.v1";
import type { ConfigVersion } from "./generated/config.v1";
import type { ErrorResponse } from "./generated/error.v1";
import type { KpiSummary } from "./generated/kpi-summary.v1";
import type { KpiTaskResult } from "./generated/kpi-task-result.v1";
import { EVENT_CATALOG, eventInfo } from "./generated/event-catalog";
import {
  chargingPlanExamples,
  chargingProblemExamples,
  commandExamples,
  commandRejectedExamples,
  commandRequestExamples,
  commandRequestOutageExamples,
  configExamples,
  configSolverExamples,
  errorExamples,
  errorSessionExamples,
  kpiSummaryExamples,
  kpiTaskResultExamples,
  kpiTaskResultUnassignedExamples,
  scenarioExamples,
  sessionExamples,
  sessionRequestAdminExamples,
  sessionRequestExamples,
  simEventExamples,
} from "./generated/examples";
import type { paths } from "./generated/openapi";
import type { Scenario } from "./generated/scenario.v1";
import type { Session } from "./generated/session.v1";
import type { SessionRequest } from "./generated/session-request.v1";
import type { SimEvent } from "./generated/sim-event.v1";

// The examples are the documents under contracts/examples/, which the Python
// contract tests (tests/test_contracts.py) validate against the JSON Schema and
// the generated Pydantic models. The generator embeds the same documents in
// examples.ts as `as const satisfies <contract>`, so type-checking the frontend
// has checked every field of every example against the generated types before
// this file runs. What is left to run is the behaviour that types cannot show.
const events: readonly SimEvent[] = simEventExamples;
const scenario: Scenario = scenarioExamples;
const configs: readonly ConfigVersion[] = [configExamples, configSolverExamples];
const summaries: readonly KpiSummary[] = [kpiSummaryExamples];
const taskResults: readonly KpiTaskResult[] = [
  kpiTaskResultExamples,
  kpiTaskResultUnassignedExamples,
];
const problem: ChargingProblem = chargingProblemExamples;
const plan: ChargingPlan = chargingPlanExamples;
const errors: readonly ErrorResponse[] = [errorExamples, errorSessionExamples];
const session: Session = sessionExamples;
const sessionRequests: readonly SessionRequest[] = [
  sessionRequestExamples,
  sessionRequestAdminExamples,
];
const commands: readonly Command[] = [commandExamples, commandRejectedExamples];
const commandRequests: readonly CommandRequest[] = [
  commandRequestExamples,
  commandRequestOutageExamples,
];

// What a page shows of a command. A receipt is read by its status: only an
// acknowledged one names a revision, and only a refused one says why.
function outcomeOf(command: Command): string {
  if (command.status === "acknowledged") {
    return `applied, the run is at revision ${command.revision}`;
  }
  return command.status === "queued" ? "waiting to be delivered" : `refused: ${command.error}`;
}

// Payload fields can only be read once the event is narrowed by its type. If
// narrowing stopped working, these would no longer type-check.
function minutesLate(event: SimEvent): number | null {
  return event.type === "task.completed" ? event.payload.tardiness_min : null;
}

function outUntil(event: SimEvent): number | null {
  return event.type === "charger.outage" ? event.payload.until_min : null;
}

function describeConfig(config: ConfigVersion): string {
  return config.kind === "objective_weights"
    ? `weights, tardiness ${config.payload.tardiness}`
    : `solver ${config.payload.algorithm}`;
}

// A client acts on the code and shows the message; only a validation error has
// fields to name.
function describeError(error: ErrorResponse): string {
  return error.error.code === "validation_error"
    ? `wrong: ${error.error.details?.map((detail) => detail.field).join(", ")}`
    : error.error.message;
}

// `noUncheckedIndexedAccess` is on, so an index may be missing. The examples are
// fixed files, so a missing entry is a failure of the test, not of the code.
function at<T>(items: readonly T[], index: number): T {
  const item = items[index];
  if (item === undefined) {
    throw new Error(`the example has no entry ${index}`);
  }
  return item;
}

function only(type: string): SimEvent {
  const matching = events.filter((event) => event.type === type);
  expect(matching).toHaveLength(1);
  return at(matching, 0);
}

describe("generated contract types", () => {
  it("list every event of the catalog, and the catalog every event type", () => {
    const catalogTypes = EVENT_CATALOG.map((info) => info.type);
    expect(new Set(catalogTypes).size).toBe(catalogTypes.length);
    for (const event of events) {
      expect(catalogTypes).toContain(event.type);
    }
    expect(new Set(events.map((event) => event.type))).toEqual(new Set(catalogTypes));
  });

  it("carry a display label and a category for each event type", () => {
    expect(eventInfo("task.completed")).toMatchObject({
      category: "task",
      label: "任务完成",
      payload: "TaskCompletedPayload",
    });
    expect(eventInfo("charger.outage").category).toBe("facility");
  });

  it("narrow an event to the payload of its type", () => {
    expect(minutesLate(only("task.completed"))).toBe(0);
    expect(minutesLate(only("task.started"))).toBeNull();
    expect(outUntil(only("charger.outage"))).toBe(185.98);
    expect(outUntil(only("charger.restored"))).toBeNull();
  });

  it("narrow a configuration profile to the payload of its kind", () => {
    expect(describeConfig(at(configs, 0))).toBe("weights, tardiness 1");
    expect(describeConfig(at(configs, 1))).toBe("solver auto");
  });

  it("describe a scenario, charging documents and KPI results field by field", () => {
    expect(scenario.chargers.map((charger) => `${charger.charger_id}@${charger.node_id}`)).toEqual([
      "EX01-C01@N00",
    ]);
    expect(at(scenario.tariff, 1).period_type).toBe("peak");
    expect(problem.vehicles.map((vehicle) => vehicle.quality_status)).toEqual(["valid"]);
    expect(plan.status).toBe("optimal");
    expect(at(plan.sessions, 0).energy_kwh).toBe(69.7);
    expect(at(summaries, 0).replan_latency_ms).toEqual({ p50: null, p95: null, max: null });
    expect(taskResults.map((result) => result.on_time)).toEqual([true, false]);
  });

  it("describe an error by a stable code, a message and the request to quote", () => {
    expect(errors.map((error) => error.error.code)).toEqual([
      "validation_error",
      "session_required",
    ]);
    expect(describeError(at(errors, 0))).toBe("wrong: expected_revision");
    expect(describeError(at(errors, 1))).toBe(
      "A request that changes something needs a session. Open one with POST /api/v1/session.",
    );
    for (const error of errors) {
      expect(error.error.request_id).toMatch(/^[0-9a-f]{16}$/);
    }
  });

  it("describe a session, and what is asked for to open one", () => {
    expect(session.role).toBe("operator");
    expect(session.csrf_token.length).toBeGreaterThanOrEqual(24);
    expect(session.expires_in_s).toBe(86400);
    // A request without the administrator code opens an operator's session.
    expect(sessionRequests.map((request) => request.admin_code ?? null)).toEqual([
      null,
      "correct-horse-battery-staple",
    ]);
  });

  it("read a command by its status, and send one with an id of its own", () => {
    expect(commands.map((command) => command.status)).toEqual(["acknowledged", "rejected"]);
    expect(outcomeOf(at(commands, 0))).toBe("applied, the run is at revision 1842");
    expect(outcomeOf(at(commands, 1))).toBe("refused: Stale revision. Refresh and retry.");
    expect(commandRequests.map((request) => request.command_id)).toEqual(["CMD-0041", "CMD-0042"]);
    // An action that needs nothing is sent without arguments.
    expect(at(commandRequests, 0).args).toBeUndefined();
    expect(at(commandRequests, 1).args?.target_id).toBe("S003-C02");
    expect(at(commandRequests, 1).args?.event_type).toBe("charger_outage");
  });

  it("expose the routes of the API by their path, and no others", () => {
    type named =
      | "/api/health"
      | "/api/ready"
      | "/api/v1/session"
      | "/api/v1/capabilities"
      | "/api/v1/runs"
      | "/api/v1/runs/{run_id}"
      | "/api/v1/runs/{run_id}/advance"
      | "/api/v1/runs/{run_id}/events"
      | "/api/v1/runs/{run_id}/snapshot"
      | "/api/v1/runs/{run_id}/snapshots"
      | "/api/v1/jobs/{job_id}"
      | "/api/v1/jobs/{job_id}/retry"
      | "/api/v1/runs/{run_id}/commands"
      | "/api/v1/commands/{command_id}"
      | "/api/v1/charging/optimize"
      | "/api/v1/charging/jobs/{job_id}"
      | "/api/v1/charging/algorithms"
      | "/api/v1/charging/validate"
      | "/api/v1/scenarios"
      | "/api/v1/scenarios/{scenario_id}"
      | "/api/v1/runs/{run_id}/kpi"
      | "/api/v1/runs/{run_id}/decisions"
      | "/api/v1/runs/{run_id}/state"
      | "/api/v1/runs/{run_id}/plans"
      | "/api/v1/runs/{run_id}/plans/{plan_id}/decision"
      | "/api/v1/runs/{run_id}/audit"
      | "/api/v1/configs"
      | "/api/v1/configs/{config_version_id}"
      | "/api/v1/configs/import-csv"
      | "/api/v1/evaluations"
      | "/api/v1/evaluations/{eval_id}"
      | "/api/v1/evaluations/{eval_id}/export";
    // A route of the API that is not named here fails the type check, as does
    // a name that is no route: the list and the document have to agree exactly.
    const noRouteLeft: [Exclude<keyof paths, named>] extends [never] ? true : never = true;
    const noNameAmiss: [Exclude<named, keyof paths>] extends [never] ? true : never = true;
    expect([noRouteLeft, noNameAmiss]).toEqual([true, true]);
  });
});
