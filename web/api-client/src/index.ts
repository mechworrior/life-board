import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type { components, paths };
export type Summary = components["schemas"]["Summary"];
export type AttentionItem = components["schemas"]["AttentionItem"];

export function createApiClient(baseUrl = "") {
  return createClient<paths>({ baseUrl });
}
