import {
  BAD_DAY,
  Done,
  dayAt,
  dayText,
  isDay,
  lastDay,
  Problem,
  primaryBtn,
  useFocusOnMount,
  useNow,
} from "@lifeboard/api-client";
import { useRef, useState } from "react";
import { useLog, useSaveWorkout, type WorkoutFields as Workout } from "./api";
import {
  BAD_MINUTES,
  parseMinutes,
  recentKinds,
  weekOf,
  workoutText,
} from "./lib";
import { type Typed, WorkoutFields } from "./ui";

/** Logs workouts, one after the other. */
export function LogWorkoutForm() {
  const [round, setRound] = useState(0);
  return (
    <OneWorkout
      key={round}
      again={round > 0}
      next={() => setRound(round + 1)}
    />
  );
}

function OneWorkout({
  again,
  next,
}: {
  again: boolean; // opened by "Log another", which had the focus
  next: () => void;
}) {
  const form = useFocusOnMount<HTMLFormElement>(again);
  const today = dayAt(useNow());
  const kinds = recentKinds(useLog(weekOf(today)).data?.workouts ?? []);
  // One id per form: a double tap, or a retry after a lost answer, saves one workout.
  const [id] = useState(() => crypto.randomUUID());
  // Without a day: today by the clock, which a form left open overnight then follows.
  const [typed, setTyped] = useState<Partial<Typed>>({});
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<Workout & { queued: boolean }>();
  const save = useSaveWorkout();
  const busy = useRef(false); // a second tap can come before React knows that it runs

  const values = { kind: "", minutes: "", note: "", day: today, ...typed };
  const kind = values.kind.trim();
  const edit = (change: Partial<Typed>) => setTyped({ ...typed, ...change });

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy.current) return;
    const minutes = parseMinutes(values.minutes);
    if (minutes === undefined) return setError(BAD_MINUTES);
    if (!isDay(values.day, today)) return setError(BAD_DAY);
    busy.current = true;
    setError("");
    const fields = {
      day: values.day,
      kind: kind || null,
      minutes,
      note: values.note.trim() || null,
      created_at: new Date().toISOString(),
      deleted_at: null,
    };
    save.mutate(
      { id, fields },
      {
        onSuccess: (result) =>
          setSaved({ ...fields, queued: "queued" in result }),
        onSettled: () => {
          busy.current = false;
        },
      },
    );
  }

  if (saved)
    return (
      <div className="space-y-3">
        <Done>
          {saved.queued ? "Saved on this device" : "Saved"}:{" "}
          {workoutText(saved)}, {dayText(saved.day)}
        </Done>
        {saved.queued && (
          <p className="text-sm">
            The server can't be reached. It will be sent when there is a
            connection.
          </p>
        )}
        <button type="button" className={primaryBtn} onClick={next}>
          Log another
        </button>
      </div>
    );

  return (
    <form
      ref={form}
      tabIndex={-1}
      aria-label="Log workout"
      className="space-y-4 outline-none"
      onSubmit={submit}
      noValidate
    >
      {kinds.length > 0 && (
        <fieldset className="min-w-0">
          <legend className="pb-1 text-sm">Recent kinds</legend>
          <div className="flex max-h-36 flex-wrap gap-2 overflow-y-auto">
            {kinds.map((k) => (
              <button
                key={k}
                type="button"
                aria-pressed={k === kind}
                className="max-w-full truncate rounded-full border px-3 py-2 text-sm aria-pressed:border-neutral-900 aria-pressed:bg-accent"
                onClick={() => edit({ kind: k === kind ? "" : k })}
              >
                {k}
              </button>
            ))}
          </div>
        </fieldset>
      )}
      <WorkoutFields values={values} last={lastDay(today)} onChange={edit} />
      {error && <Problem>{error}</Problem>}
      {save.isError && !error && <Problem>Could not save. Try again.</Problem>}
      <button
        type="submit"
        className={primaryBtn}
        aria-disabled={save.isPending}
      >
        Save
      </button>
    </form>
  );
}
