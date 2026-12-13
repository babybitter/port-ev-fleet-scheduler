import { vi } from "vitest";

/** A session of an operator, as the API answers one. */
export const OPERATOR = {
  role: "operator",
  csrf_token: "2mA5VJq0bKf8yLx1RdT9wNc4sHp7eZgU",
  expires_in_s: 86400,
} as const;

/** An answer with a body of JSON. */
export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/** An error in the shape of the contract, as the API answers one. */
export function refused(
  code: string,
  message: string,
  status: number,
  requestId = "7f3a9c2e1b4d4a0f",
): Response {
  return json({ error: { code, message, request_id: requestId } }, status);
}

/** Replace `fetch` for a test: every request goes to `answer`, and is kept. */
export function stubApi(
  answer: (request: Request) => Response | Promise<Response> = () => json(OPERATOR),
): Request[] {
  const calls: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const request = new Request(input, init);
      calls.push(request);
      return answer(request);
    }),
  );
  return calls;
}
