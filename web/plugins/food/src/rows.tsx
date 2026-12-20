// A meal or a favourite in a list, which opens into a form to correct or delete it.
import {
  type EditResult,
  type FoodFavouriteOut,
  type FoodMealOut,
  isUnreachable,
  type LocalRow,
} from "@lifeboard/api-client";
import type { UseMutationResult } from "@tanstack/react-query";
import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { FAVOURITES, MEALS, useEditRow } from "./api";
import {
  BAD_DAY,
  BAD_KCAL,
  isDay,
  kcalText,
  lastDay,
  parseKcal,
  SLOT_LABEL,
  type Slot,
} from "./lib";
import {
  KcalAndName,
  listCls,
  Problem,
  primaryBtn,
  SlotAndDay,
  secondaryBtn,
  UnsentChip,
  useFocusOnMount,
} from "./ui";

const NEEDS_CONNECTION =
  "This is already on the server. Changing it needs a connection.";

interface Typed {
  name?: string;
  kcal?: string;
  slot?: Slot;
  day?: string;
}

function EditForm<Fields extends { deleted_at: string | null }>({
  row,
  title,
  save,
  locked,
  read,
  close,
  children,
}: {
  row: Fields;
  title: string;
  save: UseMutationResult<EditResult<unknown>, Error, Partial<Fields>>;
  locked: boolean;
  read: () => Partial<Fields> | string; // what the form holds, or what is wrong with it
  close: () => void;
  children: ReactNode;
}) {
  const [error, setError] = useState("");
  const ref = useFocusOnMount<HTMLFormElement>();

  function change(changes: Partial<Fields>) {
    setError("");
    save.mutate(changes, {
      onSuccess: ({ outcome }) => {
        if (outcome !== "kept") return close();
        setError("Another device changed it just now. Look again, then save.");
      },
      onError: (e) =>
        setError(
          isUnreachable(e) ? NEEDS_CONNECTION : "Could not save. Try again.",
        ),
    });
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (save.isPending) return;
    const values = read();
    if (typeof values === "string") return setError(values);
    // Only what was changed here, so another device's edits of the rest stay.
    const changed = Object.entries(values).filter(
      ([key, value]) => value !== row[key as keyof Fields],
    );
    if (changed.length === 0) return close();
    change(Object.fromEntries(changed) as Partial<Fields>);
  }

  function remove() {
    if (save.isPending || !window.confirm(`Delete "${title}"?`)) return;
    change({ deleted_at: new Date().toISOString() } as Partial<Fields>);
  }

  return (
    <form
      ref={ref}
      tabIndex={-1}
      aria-label={`Change ${title}`}
      className="space-y-3 p-3 outline-none"
      onSubmit={submit}
      noValidate
    >
      <fieldset disabled={locked} className="min-w-0 space-y-3">
        {children}
      </fieldset>
      {locked && <p className="text-sm">{NEEDS_CONNECTION}</p>}
      {error && <Problem>{error}</Problem>}
      <div className="flex flex-wrap gap-2">
        {!locked && (
          <>
            <button
              type="submit"
              className={primaryBtn}
              aria-disabled={save.isPending}
            >
              Save
            </button>
            <button
              type="button"
              className={secondaryBtn}
              aria-disabled={save.isPending}
              onClick={remove}
            >
              Delete
            </button>
          </>
        )}
        <button
          type="button"
          className={secondaryBtn}
          aria-disabled={save.isPending}
          onClick={() => save.isPending || close()}
        >
          Back
        </button>
      </div>
    </form>
  );
}

function Item({
  children,
  form,
}: {
  children: ReactNode;
  form: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const wasOpen = useRef(false);
  const item = useRef<HTMLLIElement>(null);
  const isOpen = useRef(open);
  isOpen.current = open;
  // A row that leaves the list takes the focus with it: give that to the section's heading.
  useLayoutEffect(() => {
    const li = item.current;
    const heading = li?.closest("section")?.querySelector("h3");
    return () => {
      const { activeElement, body } = document;
      // A click does not focus a button in every browser; then the body has it.
      if (
        li?.contains(activeElement) ||
        (isOpen.current && activeElement === body)
      )
        heading?.focus();
    };
  }, []);
  const close = () => {
    wasOpen.current = true;
    setOpen(false);
  };
  if (open) return <li ref={item}>{form(close)}</li>;
  return (
    <li ref={item}>
      <button
        type="button"
        // Takes the focus back after the form.
        ref={(button) => {
          if (!button || !wasOpen.current) return;
          wasOpen.current = false;
          button.focus();
        }}
        className="flex w-full items-center gap-3 p-3 text-left text-sm hover:bg-accent"
        onClick={() => setOpen(true)}
      >
        {children}
      </button>
    </li>
  );
}

function MealForm({
  meal,
  today,
  locked,
  close,
}: {
  meal: FoodMealOut;
  today: string;
  locked: boolean;
  close: () => void;
}) {
  const save = useEditRow(MEALS, meal.id);
  const [typed, setTyped] = useState<Typed>({});
  const { name, kcal, slot, day } = {
    name: meal.name ?? "",
    kcal: String(meal.kcal),
    slot: meal.slot,
    day: meal.day,
    ...typed,
  };
  const edit = (change: Typed) => setTyped({ ...typed, ...change });

  function read() {
    const amount = parseKcal(kcal);
    if (amount === undefined) return BAD_KCAL;
    if (day !== meal.day && !isDay(day, today)) return BAD_DAY;
    return { name: name.trim() || null, kcal: amount, slot, day };
  }

  return (
    <EditForm
      row={meal}
      title={meal.name ?? SLOT_LABEL[meal.slot]}
      {...{ save, locked, read, close }}
    >
      <KcalAndName kcal={kcal} name={name} optional onChange={edit} />
      <SlotAndDay slot={slot} day={day} last={lastDay(today)} onChange={edit} />
    </EditForm>
  );
}

function FavouriteForm({
  favourite,
  locked,
  close,
}: {
  favourite: FoodFavouriteOut;
  locked: boolean;
  close: () => void;
}) {
  const save = useEditRow(FAVOURITES, favourite.id);
  const [typed, setTyped] = useState<Typed>({});
  const { name, kcal } = {
    name: favourite.name,
    kcal: String(favourite.kcal),
    ...typed,
  };

  function read() {
    const amount = parseKcal(kcal);
    if (amount === undefined) return BAD_KCAL;
    if (!name.trim()) return "A favourite needs a name.";
    return { name: name.trim(), kcal: amount };
  }

  return (
    <EditForm
      row={favourite}
      title={favourite.name}
      {...{ save, locked, read, close }}
    >
      <KcalAndName
        kcal={kcal}
        name={name}
        onChange={(change) => setTyped({ ...typed, ...change })}
      />
    </EditForm>
  );
}

/** `offline`: the rows are this device's copy, so only those still waiting can change. */
export function MealList({
  meals,
  today,
  offline,
}: {
  meals: LocalRow<FoodMealOut>[];
  today: string;
  offline: boolean;
}) {
  return (
    <ul className={listCls}>
      {meals.map((m) => (
        <Item
          key={m.id}
          form={(close) => (
            <MealForm
              meal={m}
              today={today}
              locked={offline && !m.unsent}
              close={close}
            />
          )}
        >
          <span className="min-w-0 flex-1">
            <span className="block text-xs text-foreground/60">
              {SLOT_LABEL[m.slot]}
            </span>
            {m.name && <span className="block break-words">{m.name}</span>}
          </span>
          <UnsentChip row={m} />
          <span className="shrink-0 font-medium">{kcalText(m.kcal)}</span>
        </Item>
      ))}
    </ul>
  );
}

export function FavouriteList({
  favourites,
  offline,
}: {
  favourites: LocalRow<FoodFavouriteOut>[];
  offline: boolean;
}) {
  return (
    <ul className={listCls}>
      {favourites.map((f) => (
        <Item
          key={f.id}
          form={(close) => (
            <FavouriteForm
              favourite={f}
              locked={offline && !f.unsent}
              close={close}
            />
          )}
        >
          <span className="min-w-0 flex-1 break-words">{f.name}</span>
          <UnsentChip row={f} />
          <span className="shrink-0 font-medium">{kcalText(f.kcal)}</span>
        </Item>
      ))}
    </ul>
  );
}
