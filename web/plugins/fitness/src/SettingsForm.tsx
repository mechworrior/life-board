import { type Day, GoalForm, inputCls } from "@lifeboard/api-client";
import { type LocalLog, useSaveSettings } from "./api";
import { BAD_PER_WEEK, parsePerWeek, weekGoal } from "./lib";

/** The weekly goal. The first save also stores this device's time, for the reminder. */
export function SettingsForm({
  log,
  monday,
  onSaved,
}: {
  log: LocalLog;
  monday: Day;
  onSaved?: () => void;
}) {
  const goal = weekGoal(log.goals, monday);

  function read(values: { goal: string }, goalId: string) {
    const per_week = parsePerWeek(values.goal);
    if (per_week === undefined) return BAD_PER_WEEK;
    return per_week === goal ? {} : { goal: { id: goalId, per_week } };
  }

  return (
    <GoalForm
      stored={{ goal: goal === null ? "" : String(goal) }}
      save={useSaveSettings()}
      offline={log.offline !== undefined}
      {...{ read, onSaved }}
    >
      {(values, edit) => (
        <div className="space-y-1">
          <label className="block space-y-1 text-sm">
            <span>Workouts per week</span>
            <input
              className={inputCls}
              inputMode="numeric"
              autoComplete="off"
              aria-describedby="fitness-goal-hint"
              value={values.goal}
              onChange={(e) => edit({ goal: e.target.value })}
            />
          </label>
          <p id="fitness-goal-hint" className="text-xs text-foreground/60">
            1 to 14, counted from this week on; earlier weeks keep theirs.
            Empty: no goal. If workouts are left, a reminder shows on Saturday
            and Sunday.
          </p>
        </div>
      )}
    </GoalForm>
  );
}
