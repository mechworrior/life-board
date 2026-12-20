import {
  type Day,
  deviceOffset,
  isUnreachable,
  offsetText,
} from "@lifeboard/api-client";
import { notifyManager } from "@tanstack/react-query";
import { useState } from "react";
import { type LocalLog, type SettingsChange, useSaveSettings } from "./api";
import { BAD_KCAL, goalOn, parseKcal } from "./lib";
import { inputCls, Problem, primaryBtn, secondaryBtn } from "./ui";

const NEEDS_CONNECTION = "The goal and the settings need a connection.";
const why = (error: unknown) =>
  isUnreachable(error) ? NEEDS_CONNECTION : "Could not save. Try again.";

interface Typed {
  goal?: string;
  dinner?: string;
}

/** The goal and the reminder. On the first visit it offers one at 20:00. */
export function SettingsForm({
  log,
  today,
  onSaved,
}: {
  log: LocalLog;
  today: Day;
  onSaved?: () => void;
}) {
  const first = !log.settings;
  const goal = goalOn(log.goals, today);
  const dinner = first ? "20:00" : (log.settings?.dinner_from ?? "");
  const [typed, setTyped] = useState<Typed>({});
  const [goalId, setGoalId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const save = useSaveSettings();
  const values = { goal: goal === null ? "" : String(goal), dinner, ...typed };
  const offline = log.offline !== undefined;

  function edit(change: Typed) {
    setTyped({ ...typed, ...change });
    // "Saved" is about the old values. A save that still runs has to report back.
    if (!save.isPending) save.reset();
  }

  // What was saved is now in the log. Left here, it would be sent again with the next change,
  // over what another device saved in between.
  const forget = (sent: Typed) =>
    setTyped((now) => ({
      ...(now.goal !== sent.goal && { goal: now.goal }),
      ...(now.dinner !== sent.dinner && { dinner: now.dinner }),
    }));

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (save.isPending) return;
    const kcal = values.goal.trim() ? parseKcal(values.goal) : null;
    if (kcal === undefined || kcal === 0) return setError(BAD_KCAL);
    if (values.dinner && !/^(1[6-9]|2[0-3]):\d\d$/.test(values.dinner))
      return setError("Choose a time from 16:00 to 23:59, or none.");
    setError("");
    const change: SettingsChange = {};
    if (kcal !== goal) change.goal = { id: goalId, kcal };
    if (first || values.dinner !== dinner)
      change.dinner_from = values.dinner || null;
    save.mutate(change, {
      onSuccess: () => {
        setGoalId(crypto.randomUUID());
        // After the new log has arrived here, or the old value would show for a moment.
        notifyManager.schedule(() => forget(typed));
        onSaved?.();
      },
    });
  }

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <fieldset
        disabled={offline}
        className="grid min-w-0 gap-3 sm:grid-cols-2"
      >
        <div className="space-y-1">
          <label className="block space-y-1 text-sm">
            <span>Daily goal in kcal</span>
            <input
              className={inputCls}
              inputMode="numeric"
              autoComplete="off"
              aria-describedby="food-goal-hint"
              value={values.goal}
              onChange={(e) => edit({ goal: e.target.value })}
            />
          </label>
          <p id="food-goal-hint" className="text-xs text-foreground/60">
            Counts from today; earlier days keep theirs. Empty: no goal.
          </p>
        </div>
        <div className="space-y-1">
          <label className="block space-y-1 text-sm">
            <span>Remind me to log dinner from</span>
            <input
              type="time"
              className={inputCls}
              min="16:00"
              max="23:59"
              aria-describedby="food-dinner-hint"
              value={values.dinner}
              onChange={(e) => edit({ dinner: e.target.value })}
            />
          </label>
          <p id="food-dinner-hint" className="text-xs text-foreground/60">
            16:00 to 23:59. Empty: no reminder.
          </p>
        </div>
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
  log,
  onSaved,
}: {
  log: LocalLog;
  onSaved: () => void;
}) {
  const save = useSaveSettings();
  const stored = log.settings?.utc_offset_minutes;
  const device = deviceOffset();
  if (stored === undefined || stored === device) return null;
  const offline = log.offline !== undefined;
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
