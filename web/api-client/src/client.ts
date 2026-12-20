import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

// A response that is not the one asked for; `status` is the HTTP status.
export class ApiError extends Error {
  constructor(
    readonly status: number,
    detail: unknown,
  ) {
    super(`Request failed: ${JSON.stringify(detail ?? null)}`);
  }
}

/** No answer from the app itself: offline, timed out, or only the proxy is up. */
export function isUnreachable(error: unknown): boolean {
  const { name, status } = (error ?? {}) as { name?: string; status?: number };
  return (
    error instanceof TypeError || // fetch's network error
    name === "TimeoutError" ||
    (status !== undefined && status >= 502 && status <= 504)
  );
}

// For a while after a request without an answer, the next ones don't wait for one as long.
const GONE_FOR_MS = 15_000;
const GONE_WAIT_MS = 2_000;
let goneUntil = 0;

/** A timeout for a request that this device can answer, or queue, itself. */
export const waitForServer = (ms: number) =>
  AbortSignal.timeout(Date.now() < goneUntil ? Math.min(ms, GONE_WAIT_MS) : ms);

// A request cut off by the short wait proves nothing about a slow server, so it must not prolong
// it. Such a request ends soon after the short waits do.
function noAnswer() {
  const now = Date.now();
  if (now > goneUntil + 2 * GONE_WAIT_MS) goneUntil = now + GONE_FOR_MS;
}

// Fired on window when a data request gets a 401 (session expired).
export const UNAUTHORIZED_EVENT = "lifeboard:unauthorized";

const middleware: Middleware = {
  onRequest({ request }) {
    request.headers.set("X-Lifeboard-CSRF", "1");
    return request;
  },
  onError({ error }) {
    if (isUnreachable(error)) noAnswer();
  },
  onResponse({ request, response }) {
    if (isUnreachable(response)) noAnswer();
    else goneUntil = 0;
    if (
      response.status === 401 &&
      !new URL(request.url).pathname.startsWith("/api/auth/")
    ) {
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT));
    }
  },
};

export function createApiClient(baseUrl = "") {
  const client = createClient<paths>({ baseUrl });
  client.use(middleware);
  return client;
}
