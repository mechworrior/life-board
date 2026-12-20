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

// Whether the last request got no answer. Then the next ones don't wait for one as long.
let gone = false;
const GONE_MS = 2_000;

/** A timeout for a request that this device can answer, or queue, itself. */
export const waitForServer = (ms: number) =>
  AbortSignal.timeout(gone ? Math.min(ms, GONE_MS) : ms);

// Fired on window when a data request gets a 401 (session expired).
export const UNAUTHORIZED_EVENT = "lifeboard:unauthorized";

const middleware: Middleware = {
  onRequest({ request }) {
    request.headers.set("X-Lifeboard-CSRF", "1");
    return request;
  },
  onError({ error }) {
    if (isUnreachable(error)) gone = true;
  },
  onResponse({ request, response }) {
    gone = isUnreachable(response);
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
