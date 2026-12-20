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

// Fired on window when a data request gets a 401 (session expired).
export const UNAUTHORIZED_EVENT = "lifeboard:unauthorized";

const middleware: Middleware = {
  onRequest({ request }) {
    request.headers.set("X-Lifeboard-CSRF", "1");
    return request;
  },
  onResponse({ request, response }) {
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
