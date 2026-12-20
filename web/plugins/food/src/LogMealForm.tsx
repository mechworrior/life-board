import {
  BAD_DAY,
  type Day,
  Done,
  dayAt,
  dayText,
  isDay,
  lastDay,
  Problem,
  primaryBtn,
  secondaryBtn,
  useFocusOnMount,
  useNow,
} from "@lifeboard/api-client";
import { useRef, useState } from "react";
import { type MealFields, useSaveMeal, useWeek } from "./api";
import {
  BAD_KCAL,
  kcalText,
  mealText,
  parseKcal,
  type Slot,
  slotAt,
} from "./lib";
import { KcalAndName, SlotAndDay } from "./ui";

interface Typed {
  kcal: string;
  name: string;
  // Unset: by the clock, which a form left open overnight then follows.
  slot?: Slot;
  day?: string;
}

const EMPTY: Typed = { kcal: "", name: "" };
// One id per form: a double tap, or a retry after a lost answer, saves one meal.
const newIds = () => ({
  meal: crypto.randomUUID(),
  favourite: crypto.randomUUID(),
});

/** Logs meals, one after the other. `on` is the day to offer instead of today. */
export function LogMealForm({ on }: { on?: Day }) {
  const [round, setRound] = useState(0);
  return (
    <OneMeal
      key={round}
      on={on}
      again={round > 0}
      next={() => setRound(round + 1)}
    />
  );
}

function OneMeal({
  on,
  again,
  next,
}: {
  on?: Day;
  again: boolean; // opened by "Log another", which had the focus
  next: () => void;
}) {
  const form = useFocusOnMount<HTMLFormElement>(again);
  const now = useNow();
  const today = dayAt(now);
  const favourites = useWeek(today).data?.favourites ?? [];
  const [ids] = useState(newIds);
  const [typed, setTyped] = useState(EMPTY);
  const [keep, setKeep] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<
    MealFields & { queued: boolean; favouriteFailed: boolean }
  >();
  const save = useSaveMeal();
  const busy = useRef(false); // a second tap can come before the buttons are disabled

  const { kcal } = typed;
  const name = typed.name.trim();
  const slot = typed.slot ?? slotAt(now);
  const day = typed.day ?? on ?? today;
  const picked = favourites.find(
    (f) => f.name === name && f.kcal === parseKcal(kcal),
  );
  const edit = (change: Partial<Typed>) => setTyped({ ...typed, ...change });

  function send(
    meal: Pick<MealFields, "slot" | "name" | "kcal">,
    asFavourite = false,
  ) {
    if (busy.current) return;
    busy.current = true;
    setError("");
    const row = { created_at: new Date().toISOString(), deleted_at: null };
    const fields = { day, ...meal, ...row };
    const favourite =
      asFavourite && meal.name
        ? {
            id: ids.favourite,
            fields: { name: meal.name, kcal: meal.kcal, ...row },
          }
        : undefined;
    save.mutate(
      { id: ids.meal, fields, favourite },
      {
        onSuccess: (result) => setSaved({ ...fields, ...result }),
        onSettled: () => {
          busy.current = false;
        },
      },
    );
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const amount = parseKcal(kcal);
    if (amount === undefined) return setError(BAD_KCAL);
    if (!isDay(day, today)) return setError(BAD_DAY);
    if (keep && !name) return setError("A favourite needs a name.");
    send({ slot, name: name || null, kcal: amount }, keep && !picked);
  }

  if (saved)
    return (
      <div className="space-y-3">
        <Done>
          {saved.queued ? "Saved on this device" : "Saved"}: {mealText(saved)},{" "}
          {dayText(saved.day)}
        </Done>
        {saved.queued && (
          <p className="text-sm">
            The server can't be reached. It will be sent when there is a
            connection.
          </p>
        )}
        {saved.favouriteFailed && (
          <Problem>The favourite could not be saved.</Problem>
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
      aria-label="Log meal"
      className="space-y-4 outline-none"
      onSubmit={submit}
      noValidate
    >
      {favourites.length > 0 && (
        <fieldset className="min-w-0">
          <legend className="pb-1 text-sm">Favourites</legend>
          <div className="flex max-h-36 flex-wrap gap-2 overflow-y-auto">
            {favourites.map((f) => (
              <button
                key={f.id}
                type="button"
                aria-pressed={f.id === picked?.id}
                className="max-w-full truncate rounded-full border px-3 py-2 text-sm aria-pressed:border-neutral-900 aria-pressed:bg-accent"
                onClick={() => edit({ name: f.name, kcal: String(f.kcal) })}
              >
                {f.name}{" "}
                <span className="text-foreground/60">{kcalText(f.kcal)}</span>
              </button>
            ))}
          </div>
        </fieldset>
      )}
      <KcalAndName kcal={kcal} name={typed.name} optional onChange={edit} />
      <SlotAndDay slot={slot} day={day} last={lastDay(today)} onChange={edit} />
      {!picked && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-5"
            checked={keep}
            onChange={(e) => setKeep(e.target.checked)}
          />
          Save as favourite
        </label>
      )}
      {error && <Problem>{error}</Problem>}
      {save.isError && !error && <Problem>Could not save. Try again.</Problem>}
      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          className={primaryBtn}
          aria-disabled={save.isPending}
        >
          Save
        </button>
        {day === today && (
          <button
            type="button"
            className={secondaryBtn}
            aria-disabled={save.isPending}
            onClick={() => send({ slot: "dinner", name: "Skipped", kcal: 0 })}
          >
            No dinner today
          </button>
        )}
      </div>
    </form>
  );
}
