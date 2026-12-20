// The list of a week's workouts; each row opens into a form.
import {
  BAD_DAY,
  EditForm,
  type FitnessWorkoutOut,
  isDay,
  type LocalRow,
  lastDay,
  listCls,
  RowItem,
  shortDay,
  UnsentChip,
} from "@lifeboard/api-client";
import { useEffect, useState } from "react";
import { useEditWorkout } from "./api";
import { BAD_MINUTES, parseMinutes, titleOf } from "./lib";
import { type Typed, typedOf, WorkoutFields } from "./ui";

function WorkoutForm({
  workout,
  today,
  locked,
  close,
  onOpen,
}: {
  workout: FitnessWorkoutOut;
  today: string;
  locked: boolean;
  close: () => void;
  onOpen: (change: 1 | -1) => void;
}) {
  // biome-ignore lint/correctness/useExhaustiveDependencies: when it opens and closes
  useEffect(() => {
    onOpen(1);
    return () => onOpen(-1);
  }, []);
  const save = useEditWorkout(workout.id);
  const [typed, setTyped] = useState<Partial<Typed>>({});
  const values = { ...typedOf(workout), ...typed };

  function read() {
    const minutes = parseMinutes(values.minutes);
    if (minutes === undefined) return BAD_MINUTES;
    const { day } = values;
    if (day !== workout.day && !isDay(day, today)) return BAD_DAY;
    const kind = values.kind.trim() || null;
    return { day, kind, minutes, note: values.note.trim() || null };
  }

  return (
    <EditForm
      row={workout}
      title={titleOf(workout)}
      {...{ save, locked, read, close }}
    >
      <WorkoutFields
        values={values}
        last={lastDay(today)}
        onChange={(change) => setTyped({ ...typed, ...change })}
      />
    </EditForm>
  );
}

/** `offline`: the rows are this device's copy, so only those still waiting can change. `onOpen`
 * counts the open forms. */
export function WorkoutList({
  workouts,
  today,
  offline,
  onOpen,
}: {
  workouts: LocalRow<FitnessWorkoutOut>[];
  today: string;
  offline: boolean;
  onOpen: (change: 1 | -1) => void;
}) {
  return (
    <ul className={listCls}>
      {workouts.map((w) => (
        <RowItem
          key={w.id}
          form={(close) => (
            <WorkoutForm
              workout={w}
              today={today}
              locked={offline && !w.unsent}
              close={close}
              onOpen={onOpen}
            />
          )}
        >
          <span className="min-w-0 flex-1">
            <span className="block text-xs text-foreground/60">
              {shortDay(w.day)}
            </span>
            <span className="block break-words">{titleOf(w)}</span>
            {w.note && (
              <span className="block whitespace-pre-line break-words text-foreground/60">
                {w.note}
              </span>
            )}
          </span>
          <UnsentChip row={w} />
          {w.minutes !== null && (
            <span className="shrink-0 font-medium">{w.minutes} min</span>
          )}
        </RowItem>
      ))}
    </ul>
  );
}
