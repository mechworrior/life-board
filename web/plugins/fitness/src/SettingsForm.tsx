import {
  type Day,
  inputCls,
  isUnreachable,
  OffsetNotice as Notice,
  Problem,
  primaryBtn,
} from "@lifeboard/api-client";
import { useState } from "react";
import { type LocalLog, useSaveSettings } from "./api";
import { BAD_PER_WEEK, parsePerWeek, weekGoal } from "./lib";

const NEEDS_CONNECTION = "The goal and the settings need a connection.";
const why = (error: unknown) =>
  isUnreachable(error) ? NEEDS_CONNECTION : "Could not save. Try again.";

/** The weekly goal. The first save also stores this device's time, for the reminder. */
export function SettingsForm({ log, monday }: { log: LocalLog; monday: Day }) {
  const goal = weekGoal(log.goals, monday);
  const [typed, setTyped] = useState<string>();
  const [goalId, setGoalId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const save = useSaveSettings();
  const value = typed ?? (goal === null ? "" : String(goal));
  const offline = log.offline !== undefined;

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const per_week = parsePerWeek(value);
    if (per_week === undefined) return setError(BAD_PER_WEEK);
    setError("");
    save.mutate(per_week === goal ? {} : { goal: { id: goalId, per_week } }, {
      onSuccess: () => {
        setGoalId(crypto.randomUUID());
        // Kept, it would go out again with a later save, over another device's newer goal.
        setTyped((now) => (now === typed ? undefined : now));
      },
    });
  }

  return (
    <form className="space-y-3" onSubmit={submit} noValidate>
      <fieldset disabled={offline} className="min-w-0 space-y-1">
        <label className="block space-y-1 text-sm">
          <span>Workouts per week</span>
          <input
            className={inputCls}
            inputMode="numeric"
            autoComplete="off"
            aria-describedby="fitness-goal-hint"
            value={value}
            onChange={(e) => {
              setTyped(e.target.value);
              save.reset(); // "Saved" is about the old value
            }}
          />
        </label>
        <p id="fitness-goal-hint" className="text-xs text-foreground/60">
          1 to 14, counted from this week on; earlier weeks keep theirs. Empty:
          no goal. If workouts are left, a reminder shows on Saturday and
          Sunday.
        </p>
      </fieldset>
      {offline && <p className="text-sm">{NEEDS_CONNECTION}</p>}
      {error && <Problem>{error}</Problem>}
      {save.isError && !error && <Problem>{why(save.error)}</Problem>}
      <div className="flex items-center gap-3">
        <button
          type="submit"
          className={primaryBtn}
          disabled={offline || save.isPending}
        >
          Save
        </button>
        {save.isSuccess && !error && (
          <span role="status" className="text-sm">
            Saved
          </span>
        )}
      </div>
    </form>
  );
}

export function OffsetNotice({ log }: { log: LocalLog }) {
  const save = useSaveSettings();
  return (
    <Notice
      stored={log.settings?.utc_offset_minutes}
      disabled={log.offline !== undefined || save.isPending}
      problem={save.isError ? why(save.error) : undefined}
      onUse={(utc_offset_minutes) => save.mutate({ utc_offset_minutes })}
    />
  );
}
