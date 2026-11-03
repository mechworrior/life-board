import { createApiClient } from "@lifeboard/api-client";

// Absolute: Request() rejects relative URLs outside browsers.
export const api = createApiClient(window.location.origin);
