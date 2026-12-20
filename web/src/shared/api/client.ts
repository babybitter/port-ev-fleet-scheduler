// The client of the REST API, typed by the OpenAPI document.
//
// `paths` is generated from the API's own document (contracts/generate.py), so
// a call names a path that exists, gives the body it asks for, and gets back
// what it answers. What the API answers when something goes wrong is always an
// ErrorResponse: it becomes an ApiError here, so that a caller has one kind of
// failure to look at.

import createOpenApiClient, { type Middleware } from "openapi-fetch";

import type { Accepted } from "./generated/accepted.v1";
import type { AdvanceRequest } from "./generated/advance-request.v1";
import type { Command } from "./generated/command.v1";
import type { CommandRequest } from "./generated/command-request.v1";
import type { ErrorDetail } from "./generated/error.v1";
import type { EventPage } from "./generated/event-page.v1";
import type { Job } from "./generated/job.v1";
import type { KpiSummary } from "./generated/kpi-summary.v1";
import type { KpiTaskResult } from "./generated/kpi-task-result.v1";
import type { ChargingProblem } from "./generated/charging-problem.v1";
import type { components, paths } from "./generated/openapi";
import type { Run } from "./generated/run.v1";
import type { RunRequest } from "./generated/run-request.v1";
import type { Scenario } from "./generated/scenario.v1";
import type { Session } from "./generated/session.v1";
import type { SessionRequest } from "./generated/session-request.v1";
import type { Snapshot } from "./generated/snapshot.v1";

export type Capabilities = components["schemas"]["Capabilities"];
export type ScenarioSummary = components["schemas"]["ScenarioSummary"];
export type KpiEventRef = components["schemas"]["KpiEventRef"];
export type RunKpiResponse = components["schemas"]["RunKpiResponse"];
export type DispatchDecisionItem = components["schemas"]["DispatchDecisionItem"];
export type DispatchDecisionPage = components["schemas"]["DispatchDecisionPage"];
export type RunStateResponse = components["schemas"]["RunStateResponse"];
export type RunPlansResponse = components["schemas"]["RunPlansResponse"];
export type PlanItem = components["schemas"]["PlanItem"];
export type ProposePlanRequest = components["schemas"]["ProposePlanRequest"];
export type PlanDecisionRequest = components["schemas"]["PlanDecisionRequest"];
export type PlanDecisionResponse = components["schemas"]["PlanDecisionResponse"];
export type RunAuditResponse = components["schemas"]["RunAuditResponse"];
export type AuditCommandItem = components["schemas"]["AuditCommandItem"];
export type AuditJobItem = components["schemas"]["AuditJobItem"];
export type UserActionItem = components["schemas"]["UserActionItem"];
export type StationConfigItem = components["schemas"]["StationConfigItem"];
export type ChargerConfigItem = components["schemas"]["ChargerConfigItem"];
export type TariffPeriodItem = components["schemas"]["TariffPeriodItem"];
export type ObjectiveWeightsItem = components["schemas"]["ObjectiveWeightsItem"];
export type ConfigVersionResponse = components["schemas"]["ConfigVersionResponse"];
export type ConfigDiffEntry = components["schemas"]["ConfigDiffEntry"];
export type ConfigVersionCreateResponse = components["schemas"]["ConfigVersionCreateResponse"];
export type ChargerCsvImportResponse = components["schemas"]["ChargerCsvImportResponse"];
export type ChargingAlgorithmsResponse = components["schemas"]["ChargingAlgorithmsResponse"];
export type ChargingAlgorithmInfo = components["schemas"]["ChargingAlgorithmInfo"];
export type ChargingPlanOutput = components["schemas"]["ChargingPlanOutput"];
export type ChargingPlanSession = components["schemas"]["ChargingPlanSession"];
export type ChargingAccepted = components["schemas"]["ChargingAccepted"];
export type ChargingJob = components["schemas"]["ChargingJob"];
export type ChargingValidateRequest = components["schemas"]["ChargingValidateRequest"];
export type ChargingValidateResponse = components["schemas"]["ChargingValidateResponse"];
export type EvaluationCreateRequest = components["schemas"]["EvaluationCreateRequest"];
export type EvaluationAccepted = components["schemas"]["EvaluationAccepted"];
export type EvaluationProgress = components["schemas"]["EvaluationProgress"];
export type EvaluationJobSummary = components["schemas"]["EvaluationJobSummary"];
export type EvaluationDetailResponse = components["schemas"]["EvaluationDetailResponse"];
export type { ChargingProblem } from "./generated/charging-problem.v1";
export type {
  Accepted,
  AdvanceRequest,
  Command,
  Job,
  KpiSummary,
  KpiTaskResult,
  Run,
  RunRequest,
  Scenario,
};

// The two failures that are no answer of the API, next to the codes of the
// contract.
export const UNREACHABLE = "unreachable";
export const NOT_OF_THE_CONTRACT = "http_error";

/** Why a call did not go through: an error of the contract, or a failure to reach the API. */
export class ApiError extends Error {
  /** The HTTP status; 0 when the API was not reached. */
  readonly status: number;
  /** A `code` of the contract, `unreachable`, or `http_error` when the body was no ErrorResponse. */
  readonly code: string;
  /** To quote from the log of the API; null when none came. */
  readonly requestId: string | null;
  /** What was wrong with which field, for a validation error. */
  readonly details: readonly ErrorDetail[];

  constructor(
    status: number,
    code: string,
    message: string,
    options: {
      requestId?: string | null;
      details?: readonly ErrorDetail[];
      cause?: unknown;
    } = {},
  ) {
    super(message, options.cause === undefined ? undefined : { cause: options.cause });
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = options.requestId ?? null;
    this.details = options.details ?? [];
  }

  /** True when a change was refused for want of a session, or of its token. */
  get needsSession(): boolean {
    return this.code === "session_required" || this.code === "csrf_rejected";
  }

  /** The messages of a validation error, by field. */
  fieldErrors(): Record<string, string> {
    return Object.fromEntries(this.details.map((detail) => [detail.field, detail.message]));
  }
}

type ErrorBody = {
  error: { code: string; message: string; request_id: string; details?: ErrorDetail[] };
};

function isAnError(body: unknown): body is ErrorBody {
  if (typeof body !== "object" || body === null || !("error" in body)) {
    return false;
  }
  const error: unknown = body.error;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    typeof error.code === "string" &&
    "message" in error &&
    typeof error.message === "string" &&
    "request_id" in error &&
    typeof error.request_id === "string"
  );
}

let csrfToken: string | null = null;

/** Forget the token of the session: the next change is refused until one is opened again. */
export function forgetSession(): void {
  csrfToken = null;
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

// The API asks every change for the token of the session it comes with.
const withToken: Middleware = {
  onRequest({ request }) {
    if (!SAFE_METHODS.has(request.method) && csrfToken !== null) {
      request.headers.set("X-CSRF-Token", csrfToken);
    }
    return request;
  },
};

// What is not a success is thrown, in the shape of the contract when the body has one.
const throwsErrors: Middleware = {
  async onResponse({ response }) {
    if (response.ok) {
      return response;
    }
    const body: unknown = await response.json().catch(() => undefined);
    if (isAnError(body)) {
      throw new ApiError(response.status, body.error.code, body.error.message, {
        requestId: body.error.request_id,
        details: body.error.details,
      });
    }
    throw new ApiError(
      response.status,
      NOT_OF_THE_CONTRACT,
      `The API answered ${response.status}, and not in the shape of the contract.`,
      { requestId: response.headers.get("x-request-id") },
    );
  },
  onError({ error }) {
    throw new ApiError(0, UNREACHABLE, "The API cannot be reached.", { cause: error });
  },
};

// `fetch` is taken at the time of each call, as a browser page takes it, and not
// once when this module is read: a test can then stand in its own.
export const api = createOpenApiClient<paths>({
  baseUrl: "",
  fetch: (request: Request, init?: RequestInit) => globalThis.fetch(request, init),
});
api.use(withToken, throwsErrors);

function answered<T>(result: { data?: T | undefined }): T {
  if (result.data === undefined) {
    throw new ApiError(0, NOT_OF_THE_CONTRACT, "The API answered with no body.");
  }
  return result.data;
}

/** Open a session, and keep its token for the changes that follow. */
export async function openSession(body: SessionRequest = {}): Promise<Session> {
  const session = answered(await api.POST("/api/v1/session", { body }));
  csrfToken = session.csrf_token;
  return session;
}

/** End the session of the page, and forget its token. */
export async function endSession(): Promise<void> {
  await api.DELETE("/api/v1/session"); // the token is still asked for
  forgetSession();
}

/** Send a command to a run, and get its receipt. */
export async function sendCommand(runId: string, body: CommandRequest): Promise<Command> {
  return answered(
    await api.POST("/api/v1/runs/{run_id}/commands", {
      params: { path: { run_id: runId } },
      body,
    }),
  );
}

/** Read the receipt of a command, to see whether it is still queued. */
export async function readCommand(commandId: string): Promise<Command> {
  return answered(
    await api.GET("/api/v1/commands/{command_id}", {
      params: { path: { command_id: commandId } },
    }),
  );
}

/** List recent simulation runs, newest first, with optional filters. */
export async function listRuns(
  filters: { scenarioId?: string; policy?: string; status?: string; limit?: number } = {},
): Promise<Run[]> {
  return answered(
    await api.GET("/api/v1/runs", {
      params: {
        query: {
          ...(filters.scenarioId !== undefined ? { scenario_id: filters.scenarioId } : {}),
          ...(filters.policy !== undefined ? { policy: filters.policy } : {}),
          ...(filters.status !== undefined ? { status: filters.status } : {}),
          ...(filters.limit !== undefined ? { limit: filters.limit } : {}),
        },
      },
    }),
  );
}

/** Read current metadata, progress, and live worker status of a run. */
export async function readRun(runId: string): Promise<Run> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}", {
      params: { path: { run_id: runId } },
    }),
  );
}

/** Read ordered events for a run after `afterSeq`, used for catchup and replay. */
export async function readRunEvents(runId: string, afterSeq = 0, limit = 500): Promise<EventPage> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/events", {
      params: {
        path: { run_id: runId },
        query: { after_seq: afterSeq, limit },
      },
    }),
  );
}

/** Read a saved snapshot of a run: by `snapshotSeq`, `atMin`, or the latest snapshot. */
export async function readRunSnapshot(
  runId: string,
  options: { atMin?: number; snapshotSeq?: number } = {},
): Promise<Snapshot> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/snapshots", {
      params: {
        path: { run_id: runId },
        query: {
          ...(options.atMin !== undefined ? { at_min: options.atMin } : {}),
          ...(options.snapshotSeq !== undefined ? { snapshot_seq: options.snapshotSeq } : {}),
        },
      },
    }),
  );
}

/** Read simulation worker capabilities (supported policies, limits, and code fingerprint). */
export async function readCapabilities(): Promise<Capabilities> {
  return answered(await api.GET("/api/v1/capabilities"));
}

/** Create a new simulation run and queue its `run.start` job. */
export async function createRun(body: RunRequest): Promise<Accepted> {
  return answered(await api.POST("/api/v1/runs", { body }));
}

/** Queue a `run.advance` job to step or advance to target shift time. */
export async function advanceRun(runId: string, body: AdvanceRequest = {}): Promise<Accepted> {
  return answered(
    await api.POST("/api/v1/runs/{run_id}/advance", {
      params: { path: { run_id: runId } },
      body,
    }),
  );
}

/** Queue a `run.snapshot` job to save current simulation engine state. */
export async function snapshotRun(runId: string): Promise<Accepted> {
  return answered(
    await api.POST("/api/v1/runs/{run_id}/snapshot", {
      params: { path: { run_id: runId } },
    }),
  );
}

/** Read status and progress of an asynchronous simulation job. */
export async function readJob(jobId: string): Promise<Job> {
  return answered(
    await api.GET("/api/v1/jobs/{job_id}", {
      params: { path: { job_id: jobId } },
    }),
  );
}

/** Re-queue a failed retryable simulation job from the run's latest snapshot. */
export async function retryJob(jobId: string): Promise<Accepted> {
  return answered(
    await api.POST("/api/v1/jobs/{job_id}/retry", {
      params: { path: { job_id: jobId } },
    }),
  );
}

/** List all imported scenarios, optionally filtered by load regime. */
export async function listScenarios(
  loadRegime?: "normal" | "peak" | "stress",
): Promise<ScenarioSummary[]> {
  return answered(
    await api.GET("/api/v1/scenarios", {
      params: {
        query: loadRegime ? { load_regime: loadRegime } : {},
      },
    }),
  );
}

/** Read full scenario graph, travel matrix, fleet, tasks, chargers, and disturbances. */
export async function readScenario(
  scenarioId: string,
  configVersionId?: string,
): Promise<Scenario> {
  return answered(
    await api.GET("/api/v1/scenarios/{scenario_id}", {
      params: {
        path: { scenario_id: scenarioId },
        query: configVersionId ? { config_version_id: configVersionId } : {},
      },
    }),
  );
}

/** Read run KPI summary, task breakdown, baseline comparison, and clickable event refs. */
export async function readRunKpi(runId: string): Promise<RunKpiResponse> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/kpi", {
      params: { path: { run_id: runId } },
    }),
  );
}

/** Read paginated dispatch decisions with rationale and candidate comparisons. */
export async function readRunDecisions(
  runId: string,
  options: {
    offset?: number;
    limit?: number;
    trigger?: string;
    vehicleId?: string;
    taskId?: string;
    order?: "asc" | "desc";
  } = {},
): Promise<DispatchDecisionPage> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/decisions", {
      params: {
        path: { run_id: runId },
        query: {
          ...(options.offset !== undefined ? { offset: options.offset } : {}),
          ...(options.limit !== undefined ? { limit: options.limit } : {}),
          ...(options.trigger !== undefined ? { trigger: options.trigger } : {}),
          ...(options.vehicleId !== undefined ? { vehicle_id: options.vehicleId } : {}),
          ...(options.taskId !== undefined ? { task_id: options.taskId } : {}),
          ...(options.order !== undefined ? { order: options.order } : {}),
        },
      },
    }),
  );
}

/** Read committed runtime state read models for a run. */
export async function readRunState(runId: string): Promise<RunStateResponse> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/state", {
      params: { path: { run_id: runId } },
    }),
  );
}

/** List proposed and historical dispatch plans for a run. */
export async function readRunPlans(runId: string): Promise<RunPlansResponse> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/plans", {
      params: { path: { run_id: runId } },
    }),
  );
}

/** Snapshot the run's current revision as a reviewable `proposed` plan. */
export async function proposeRunPlan(
  runId: string,
  body: ProposePlanRequest = {},
): Promise<PlanItem> {
  return answered(
    await api.POST("/api/v1/runs/{run_id}/plans", {
      params: { path: { run_id: runId } },
      body,
    }),
  );
}

/** Approve, modify, or reject a proposed plan (checks revision and records `user_action`). */
export async function decideRunPlan(
  runId: string,
  planId: string,
  body: PlanDecisionRequest,
): Promise<PlanDecisionResponse> {
  return answered(
    await api.POST("/api/v1/runs/{run_id}/plans/{plan_id}/decision", {
      params: { path: { run_id: runId, plan_id: planId } },
      body,
    }),
  );
}

/** Read unified audit trail (commands, user actions, observation receipts, jobs). */
export async function readRunAudit(runId: string, limit = 100): Promise<RunAuditResponse> {
  return answered(
    await api.GET("/api/v1/runs/{run_id}/audit", {
      params: { path: { run_id: runId }, query: { limit } },
    }),
  );
}

/** List saved immutable charging configuration versions. */
export async function listConfigs(limit = 50): Promise<ConfigVersionResponse[]> {
  return answered(
    await api.GET("/api/v1/configs", {
      params: { query: { limit } },
    }),
  );
}

/** Read one immutable charging configuration version by ID. */
export async function readConfig(configVersionId: string): Promise<ConfigVersionResponse> {
  return answered(
    await api.GET("/api/v1/configs/{config_version_id}", {
      params: { path: { config_version_id: configVersionId } },
    }),
  );
}

/** Validate and persist a new immutable charging configuration version. */
export async function createConfig(body: {
  shift_length_min: number;
  stations: StationConfigItem[];
  chargers: ChargerConfigItem[];
  tariff: TariffPeriodItem[];
  weights: ObjectiveWeightsItem;
  notes?: string | null;
}): Promise<ConfigVersionCreateResponse> {
  return answered(await api.POST("/api/v1/configs", { body }));
}

/** Parse and validate charger CSV rows on the server. */
export async function importChargersCsv(csvText: string): Promise<ChargerCsvImportResponse> {
  return answered(
    await api.POST("/api/v1/configs/import-csv", {
      body: { csv_text: csvText },
    }),
  );
}

/** List registered charging optimization plugins and the active fallback chain. */
export async function listChargingAlgorithms(): Promise<ChargingAlgorithmsResponse> {
  return answered(await api.GET("/api/v1/charging/algorithms"));
}

/** Run charging optimization synchronously (200) or enqueue an async job (202). */
export async function optimizeCharging(
  problem: ChargingProblem,
  options: { asyncMode?: boolean; fallback?: boolean } = {},
): Promise<
  { kind: "plan"; plan: ChargingPlanOutput } | { kind: "accepted"; accepted: ChargingAccepted }
> {
  const result = await api.POST("/api/v1/charging/optimize", {
    headers: options.fallback ? { "X-Charging-Fallback": "1" } : {},
    params: { query: options.asyncMode ? { async_mode: true } : {} },
    body: problem,
  });
  if (result.response.status === 202) {
    return { kind: "accepted", accepted: answered({ data: result.data as ChargingAccepted }) };
  }
  return { kind: "plan", plan: answered({ data: result.data as ChargingPlanOutput }) };
}

/** Poll an asynchronous charging optimization job queued by `optimizeCharging`. */
export async function readChargingJob(jobId: string): Promise<ChargingJob> {
  return answered(
    await api.GET("/api/v1/charging/jobs/{job_id}", {
      params: { path: { job_id: jobId } },
    }),
  );
}

/** Independently validate a proposed charging plan against all hard constraints. */
export async function validateChargingPlan(
  problem: ChargingProblem,
  plan: ChargingPlanOutput,
): Promise<ChargingValidateResponse> {
  return answered(
    await api.POST("/api/v1/charging/validate", {
      body: { problem, plan },
    }),
  );
}

/** List recent leased batch evaluation jobs newest-first. */
export async function listEvaluations(limit = 30): Promise<EvaluationJobSummary[]> {
  return answered(
    await api.GET("/api/v1/evaluations", {
      params: { query: { limit } },
    }),
  );
}

/** Enqueue an asynchronous leased batch evaluation job (202 Accepted). */
export async function createEvaluation(body: EvaluationCreateRequest): Promise<EvaluationAccepted> {
  return answered(await api.POST("/api/v1/evaluations", { body }));
}

/** Read live progress, lease status, group metrics, paired deltas, and fingerprints of one job. */
export async function readEvaluation(evalId: string): Promise<EvaluationDetailResponse> {
  return answered(
    await api.GET("/api/v1/evaluations/{eval_id}", {
      params: { path: { eval_id: evalId } },
    }),
  );
}

/** Build the direct download URL for exporting an evaluation report in JSON/CSV/Markdown. */
export function evaluationExportUrl(
  evalId: string,
  format: "json" | "csv" | "csv_zh" | "trials_csv" | "markdown",
): string {
  return `/api/v1/evaluations/${encodeURIComponent(evalId)}/export?format=${format}`;
}
