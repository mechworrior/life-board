// The lists of meals and favourites; each row opens into a form.
import {
  BAD_DAY,
  EditForm,
  type FoodFavouriteOut,
  type FoodMealOut,
  isDay,
  type LocalRow,
  lastDay,
  listCls,
  RowItem,
  UnsentChip,
} from "@lifeboard/api-client";
import { useState } from "react";
import { FAVOURITES, MEALS, useEditRow } from "./api";
import { BAD_KCAL, kcalText, parseKcal, SLOT_LABEL, type Slot } from "./lib";
import { KcalAndName, SlotAndDay } from "./ui";

interface Typed {
  name?: string;
  kcal?: string;
  slot?: Slot;
  day?: string;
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
        <RowItem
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
        </RowItem>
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
        <RowItem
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
        </RowItem>
      ))}
    </ul>
  );
}
