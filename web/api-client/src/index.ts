import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type { components, paths };
export type Summary = components["schemas"]["Summary"];
export type AttentionItem = components["schemas"]["AttentionItem"];
export type PluginInfo = components["schemas"]["PluginInfo"];
export type Summaries = components["schemas"]["Summaries"];
export type SummaryOk = components["schemas"]["SummaryOk"];
export type SummaryError = components["schemas"]["SummaryError"];

export function createApiClient(baseUrl = "") {
  return createClient<paths>({ baseUrl });
}
