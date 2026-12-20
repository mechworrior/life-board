// The form for a goal and the settings, and the notice about the reminder's clock.
import { type FormEvent, type ReactNode, useState } from "react";
import { isUnreachable } from "./client";
import { deviceOffset, offsetText } from "./days";
import { Problem, primaryBtn, secondaryBtn } from "./ui";

const NEEDS_CONNECTION = "The goal and the settings need a connection.";
const why = (error: unknown) =>
  isUnreachable(error) ? NEEDS_CONNECTION : "Could not save. Try again.";

/** A mutation that saves what changed, and shows the saved values at once. */
interface Save<Change> {
  isPending: boolean;
  isSuccess: boolean;
  isError: boolean;
  error: Error | null;
  reset(): void;
  mutate(change: Change, then: { onSuccess: () => void }): void;
}

export function GoalForm<Values extends Record<string, string>, Change>({
  stored,
  save,
  offline,
  read,
  onSaved,
  children,
}: {
  stored: Values; // the saved values, as text
  save: Save<Change>;
  offline: boolean;
  // What to save, or what is wrong with it. A new goal gets this id.
  read: (values: Values, goalId: string) => Change | string;
  onSaved?: () => void;
  children: (
    values: Values,
    edit: (change: Partial<Values>) => void,
  ) => ReactNode;
}) {
  const [typed, setTyped] = useState<Partial<Values>>({});
  const [goalId, setGoalId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const values = { ...stored, ...typed };

  function edit(change: Partial<Values>) {
    setTyped({ ...typed, ...change });
    // "Saved" is about the old values. A save that still runs has to report back.
    if (!save.isPending) save.reset();
  }

  // What was saved is now in the log. Left here, it would be sent again with the next change,
  // over what another device saved in between.
  const forget = (sent: Partial<Values>) =>
    setTyped(
      (now) =>
        Object.fromEntries(
          Object.entries(now).filter(([key, value]) => value !== sent[key]),
        ) as Partial<Values>,
    );

  function submit(e: FormEvent) {
    e.preventDefault();
    if (save.isPending) return;
    const change = read(values, goalId);
    if (typeof change === "string") return setError(change);
    setError("");
    save.mutate(change, {
      onSuccess: () => {
        setGoalId(crypto.randomUUID());
        // After the new log has arrived here, or the old value would show for a moment: TanStack
        // Query hands it out in a timeout it has set before this one.
        setTimeout(() => forget(typed));
        onSaved?.();
      },
    });
  }

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <fieldset disabled={offline} className="min-w-0">
        {children(values, edit)}
      </fieldset>
      {offline && <p className="text-sm">{NEEDS_CONNECTION}</p>}
      {error && <Problem>{error}</Problem>}
      {save.isError && !error && <Problem>{why(save.error)}</Problem>}
      <div className="flex items-center gap-3">
        <button
          type="submit"
          className={primaryBtn}
          disabled={offline}
          aria-disabled={save.isPending}
        >
          Save
        </button>
        {save.isSuccess && !error && Object.keys(typed).length === 0 && (
          <span role="status" className="text-sm">
            Saved
          </span>
        )}
      </div>
    </form>
  );
}

/** Shown while this device's clock is not the one the reminder goes by. It never switches by
 * itself: a phone abroad and a PC at home would keep changing it back. */
export function OffsetNotice({
  stored,
  save,
  offline,
  onSaved,
}: {
  stored?: number; // minutes from UTC; unset: there are no settings yet
  save: Save<{ utc_offset_minutes: number }>;
  offline: boolean;
  onSaved: () => void; // the notice is then gone, and the focus with it
}) {
  const device = deviceOffset();
  if (stored === undefined || stored === device) return null;
  return (
    <div className="space-y-2 rounded-lg border border-amber-500 p-3 text-sm">
      <p>
        Reminders use {offsetText(stored)}, this device is on{" "}
        {offsetText(device)}.
      </p>
      <button
        type="button"
        className={secondaryBtn}
        disabled={offline}
        aria-disabled={save.isPending}
        onClick={() => {
          if (!save.isPending)
            save.mutate({ utc_offset_minutes: device }, { onSuccess: onSaved });
        }}
      >
        Use this device's time
      </button>
      {save.isError && <Problem>{why(save.error)}</Problem>}
    </div>
  );
}
