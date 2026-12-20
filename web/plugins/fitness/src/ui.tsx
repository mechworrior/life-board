import {
  FIRST_DAY,
  type FitnessWorkoutOut,
  inputCls,
} from "@lifeboard/api-client";

/** What the fields of a workout hold, as typed. */
export interface Typed {
  kind: string;
  minutes: string;
  day: string;
  note: string;
}

export const typedOf = (workout: FitnessWorkoutOut): Typed => ({
  kind: workout.kind ?? "",
  minutes: workout.minutes === null ? "" : String(workout.minutes),
  day: workout.day,
  note: workout.note ?? "",
});

/** The fields of both forms. Only the day is needed. */
export function WorkoutFields({
  values,
  last,
  onChange,
}: {
  values: Typed;
  last: string; // the latest day to offer
  onChange: (change: Partial<Typed>) => void;
}) {
  return (
    <div className="space-y-3">
      <label className="block space-y-1 text-sm">
        <span>Kind (optional)</span>
        <input
          className={inputCls}
          autoComplete="off"
          maxLength={100}
          value={values.kind}
          onChange={(e) => onChange({ kind: e.target.value })}
        />
      </label>
      {/* One column where a date would be cut off: the form in a past week on a small phone. */}
      <div className="grid grid-cols-[repeat(auto-fit,minmax(8.5rem,1fr))] gap-3">
        <label className="block min-w-0 space-y-1 text-sm">
          <span>Minutes (optional)</span>
          <input
            className={inputCls}
            inputMode="numeric"
            autoComplete="off"
            value={values.minutes}
            onChange={(e) => onChange({ minutes: e.target.value })}
          />
        </label>
        <label className="block min-w-0 space-y-1 text-sm">
          <span>Day</span>
          <input
            type="date"
            className={inputCls}
            min={FIRST_DAY}
            max={last}
            value={values.day}
            onChange={(e) => onChange({ day: e.target.value })}
          />
        </label>
      </div>
      <label className="block space-y-1 text-sm">
        <span>Note (optional)</span>
        <textarea
          className={inputCls}
          rows={2}
          maxLength={1000}
          value={values.note}
          onChange={(e) => onChange({ note: e.target.value })}
        />
      </label>
    </div>
  );
}
