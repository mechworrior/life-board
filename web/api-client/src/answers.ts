// Answers to a plugin's questions: the server's, or this device's while it can't be reached.
import { ApiError, isUnreachable, waitForServer } from "./client";
import { FALLBACK_MS } from "./rows";

/** The data of an API answer; throws an ApiError when there is none. */
export function unwrap<T>(res: {
  data?: T;
  error?: unknown;
  response: Response;
}): T {
  if (res.data === undefined)
    throw new ApiError(res.response.status, res.error);
  return res.data;
}

/** Set on an answer that came from the copy on this device. */
export interface FromCopy {
  offline?: { copiedAt?: string }; // unset copiedAt: the copy is incomplete
}

/** The copy on this device cannot answer. */
export class NoCopyError extends Error {}

/** The server's answer, or this device's when the server can't be reached. */
export async function orOffline<T>(
  ask: (signal: AbortSignal) => Promise<T>,
  offline: () => Promise<T>,
): Promise<T> {
  try {
    return await ask(waitForServer(FALLBACK_MS));
  } catch (error) {
    if (!isUnreachable(error)) throw error;
    return offline().catch((e) => {
      throw e instanceof NoCopyError ? e : error;
    });
  }
}

const ASK_AGAIN_MS = 20_000;

/** Query options that replace an offline answer when the connection is back, or when the server
 * answers again. Use them with networkMode "always". */
export const askAgain = {
  refetchOnReconnect: true, // not the default with networkMode "always"
  refetchInterval: (query: { state: { data?: FromCopy } }) =>
    query.state.data?.offline ? ASK_AGAIN_MS : (false as const),
};
