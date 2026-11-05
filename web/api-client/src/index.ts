import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type { components, paths };
export type Summary = components["schemas"]["Summary"];
export type AttentionItem = components["schemas"]["AttentionItem"];
export type PluginInfo = components["schemas"]["PluginInfo"];
export type Summaries = components["schemas"]["Summaries"];
export type SummaryOk = components["schemas"]["SummaryOk"];
export type SummaryError = components["schemas"]["SummaryError"];
export type SeriesStatus = components["schemas"]["SeriesStatus"];
export type CheckOwnedResponse = components["schemas"]["CheckOwnedResponse"];
export type LookupResult = components["schemas"]["LookupResult"];
export type LibraryCollectionList =
  components["schemas"]["LibraryCollectionList"];
export type LibraryCollectionOut =
  components["schemas"]["LibraryCollectionOut"];
export type LibraryItemList = components["schemas"]["LibraryItemList"];
export type LibraryItemIn = components["schemas"]["LibraryItemIn"];
export type LibraryItemOut = components["schemas"]["LibraryItemOut"];
export type Me = components["schemas"]["Me"];
export type CreationOptions =
  components["schemas"]["PublicKeyCredentialCreationOptionsJSON"];
export type RequestOptions =
  components["schemas"]["PublicKeyCredentialRequestOptionsJSON"];
export type RegistrationCredential =
  components["schemas"]["RegistrationResponseJSON"];
export type AuthenticationCredential =
  components["schemas"]["AuthenticationResponseJSON"];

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
