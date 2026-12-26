// What the shell runs for the Library in each sync round, after it has sent the queue of items:
// the photos that wait (they need their item on the server first), then the offline copy.
import { pullItems } from "./offline";
import { sendWaitingPhotos } from "./photo-queue";

/** WebPlugin.pullOffline. Both parts always run; the first failure is reported (so that the
 * shell tries again later when it was a connection that failed). */
export async function syncLibrary(): Promise<void> {
  let failure: unknown;
  await sendWaitingPhotos().catch((error) => {
    failure ??= error;
  });
  await pullItems().catch((error) => {
    failure ??= error;
  });
  if (failure) throw failure;
}
