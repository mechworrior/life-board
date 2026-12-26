// Photos that could not be sent yet: kept on this device (IndexedDB, as the resized Blob) and
// sent in the shell's sync rounds, after the items that wait (docs/plugins/ani-colle.md, step 5).
// The store is shared code (api-client offline.ts, so that signing out sees it); what to send,
// when, and what to tell the user is here.
import {
  ApiError,
  createApiClient,
  FileQueueFull,
  findQueued,
  listFiles,
  QUEUE_EVENT,
  type QueuedFile,
  queueFile,
  refuseFile,
  removeFile,
} from "@lifeboard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { ITEMS } from "./items";
import { type LocalItem, queueKey } from "./offline";
import { PhotoError, photoForm } from "./photos";

const PLUGIN = ITEMS.plugin;
export const MAX_QUEUED = 20;
export const MAX_QUEUED_BYTES = 50 * 1024 * 1024;
const SEND_TIMEOUT_MS = 60_000;

export type WaitingPhoto = QueuedFile;

/** Keeps a photo until it can be sent. Throws PhotoError, with a message for the user, when it
 * cannot be kept: too many or too much waiting, or no IndexedDB. */
export async function queuePhoto(
  itemId: string,
  label: string,
  blob: Blob,
  id: string,
) {
  try {
    await queueFile(
      { plugin: PLUGIN, id, parent: itemId, blob, label },
      { count: MAX_QUEUED, bytes: MAX_QUEUED_BYTES },
    );
  } catch (error) {
    if (error instanceof FileQueueFull)
      throw new PhotoError(
        error.reason === "count"
          ? `${MAX_QUEUED} photos are already waiting on this device. Connect to the server to send them, then add more.`
          : `The photos waiting on this device already take about ${MAX_QUEUED_BYTES / 1024 / 1024} MB. Connect to the server to send them, then add more.`,
      );
    throw new PhotoError(
      "This device cannot keep the photo until you are online.",
    );
  }
}

/** Every photo waiting on this device, oldest first, refused ones included. */
export const waitingPhotos = (): Promise<WaitingPhoto[]> =>
  listFiles(PLUGIN).catch(() => []); // no IndexedDB: nothing waits

/** Drops a waiting photo from this device. */
export const removeWaitingPhoto = removeFile;

/** What the server said, for a photo it will not take. */
function reason(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | undefined)?.detail;
  if (status === 413) return "The photo is too large (8 MB at most).";
  if (status === 404)
    return "The server has no such item (it may have been deleted).";
  if ((status === 409 || status === 422) && typeof detail === "string")
    return `The server refused the photo: ${detail}.`;
  return `The server refused the photo (${status}).`;
}

/**
 * Sends the waiting photos, oldest first; the shell calls it inside its sync lock, after the
 * queue of items. A photo whose item still waits stays until that is sent. It leaves the queue
 * when the server has it. A 4xx other than 401 stays, with the server's reason, until the user
 * removes it. Throws a 503 ApiError when something is left to try again: no answer, a 5xx, or an
 * item that is not sent yet. A 401 stops the round and keeps everything.
 */
export async function sendWaitingPhotos(): Promise<void> {
  const api = createApiClient(window.location.origin);
  let again = false;
  for (const file of await waitingPhotos()) {
    if (file.error) continue;
    const item = await findQueued(queueKey(file.parent)).catch(() => undefined);
    // Lost to a newer row: the server has the item. Refused: it stays until that is sorted out.
    if (item && !item.kept) {
      again ||= !item.error;
      continue;
    }
    const form = photoForm(file.id, file.blob);
    const answer = await api
      .POST("/api/library/items/{item_id}/photos", {
        params: { path: { item_id: file.parent } },
        body: { file: "" }, // the form above is what is sent
        bodySerializer: () => form,
        signal: AbortSignal.timeout(SEND_TIMEOUT_MS),
      })
      .catch(() => undefined); // offline or timed out
    if (!answer) {
      again = true;
      continue;
    }
    const { status } = answer.response;
    if (answer.response.ok) await removeFile(file.id);
    else if (status === 401)
      break; // the client has told the shell; sign-in sends again
    else if (status >= 500 || status === 408 || status === 429) again = true;
    else await refuseFile(file.id, reason(status, answer.error));
  }
  if (again) throw new ApiError(503, undefined);
}

const WAITING = ["library", "waiting", "photos"] as const;

// Everything below refreshes when the queue changes, here or in another tab.
function useRefreshOnQueue() {
  const qc = useQueryClient();
  useEffect(() => {
    const changed = () =>
      void qc.invalidateQueries({ queryKey: ["library", "waiting"] });
    window.addEventListener(QUEUE_EVENT, changed);
    return () => window.removeEventListener(QUEUE_EVENT, changed);
  }, [qc]);
}

/** Whether the item itself is still unsent, now: its queue entry, unless the server has the row
 * (the entry lost to a newer one). `first` is what to say until the queue has been read. */
export function useItemUnsent(
  itemId: string,
  first: LocalItem["unsent"],
): LocalItem["unsent"] {
  useRefreshOnQueue();
  const { data } = useQuery({
    queryKey: ["library", "waiting", "item", itemId],
    networkMode: "always",
    retry: false,
    refetchOnWindowFocus: false,
    placeholderData: first === "refused" ? "refused" : first ? "waiting" : null,
    queryFn: async () => {
      const entry = await findQueued(queueKey(itemId)).catch(() => undefined);
      return !entry || entry.kept ? null : entry.error ? "refused" : "waiting";
    },
  });
  return data ?? undefined;
}

/** The photos of one item that wait on this device. */
export function useWaitingPhotos(itemId: string): WaitingPhoto[] {
  useRefreshOnQueue();
  const { data } = useQuery({
    queryKey: WAITING,
    networkMode: "always",
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: waitingPhotos,
  });
  return (data ?? []).filter((w) => w.parent === itemId);
}
