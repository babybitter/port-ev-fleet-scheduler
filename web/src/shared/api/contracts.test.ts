import { describe, expect, it } from "vitest";
import type { ChargingPlan } from "./generated/charging-plan.v1";
import type { ChargingProblem } from "./generated/charging-problem.v1";
import type { ConfigVersion } from "./generated/config.v1";
import type { ErrorResponse } from "./generated/error.v1";
import type { KpiSummary } from "./generated/kpi-summary.v1";
import type { KpiTaskResult } from "./generated/kpi-task-result.v1";
import { EVENT_CATALOG, eventInfo } from "./generated/event-catalog";
import {
  chargingPlanExamples,
  chargingProblemExamples,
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

  it("expose the routes of the API by their path", () => {
    const routes: readonly (keyof paths)[] = ["/api/health", "/api/ready", "/api/v1/session"];
    expect(routes).toEqual(["/api/health", "/api/ready", "/api/v1/session"]);
  });
});
