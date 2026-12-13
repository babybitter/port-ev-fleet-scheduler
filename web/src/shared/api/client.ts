// The client of the REST API, typed by the OpenAPI document.
//
// `paths` is generated from the API's own document (contracts/generate.py), so
// a call names a path that exists, gives the body it asks for, and gets back
// what it answers. What the API answers when something goes wrong is always an
// ErrorResponse: it becomes an ApiError here, so that a caller has one kind of
// failure to look at.

import createOpenApiClient, { type Middleware } from "openapi-fetch";

import type { Command } from "./generated/command.v1";
import type { CommandRequest } from "./generated/command-request.v1";
import type { ErrorDetail } from "./generated/error.v1";
import type { paths } from "./generated/openapi";
import type { Session } from "./generated/session.v1";
import type { SessionRequest } from "./generated/session-request.v1";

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
