import { addDays, type Day, dayAt } from "@lifeboard/api-client";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { type ReactNode, useState } from "react";
import { covers, type LocalLog, useLog, useWeek } from "./api";
import { LogMealForm } from "./LogMealForm";
import {
  dayText,
  goalOn,
  kcalText,
  lastDay,
  ofGoal,
  SLOTS,
  shortDay,
  totalOf,
} from "./lib";
import { FavouriteList, MealList } from "./rows";
import { OffsetNotice, SettingsForm } from "./SettingsForm";
import { CopyNote, listCls, primaryBtn, secondaryBtn, useNow } from "./ui";

type Meal = LocalLog["meals"][number];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3">
      <h3 className="font-semibold">{title}</h3>
      {children}
    </section>
  );
}

const mealsOn = (log: LocalLog, day: Day) =>
  log.meals.filter((m) => m.day === day);

const bySlot = (a: Meal, b: Meal) =>
  SLOTS.indexOf(a.slot) - SLOTS.indexOf(b.slot) ||
  Date.parse(a.created_at) - Date.parse(b.created_at);

function DayTotal({ log, day }: { log: LocalLog; day: Day }) {
  const meals = mealsOn(log, day);
  if (!covers(log, day))
    // An empty day would read as "nothing eaten".
    return (
      <p className="text-sm">
        This day is not in the copy on this device
        {meals.length > 0 && "; only meals still to be sent are shown"}.
      </p>
    );
  const total = totalOf(meals);
  const goal = goalOn(log.goals, day);
  const waiting = totalOf(meals.filter((m) => m.unsent === "waiting"));
  return (
    <div className="space-y-2">
      <p className="text-2xl font-semibold">{ofGoal(total, goal)}</p>
      {goal !== null && (
        <div
          aria-hidden="true"
          className="h-2 overflow-hidden rounded-full bg-neutral-200"
        >
          <div
            className="h-full bg-neutral-900"
            style={{ width: `${Math.min(100, (100 * total) / goal)}%` }}
          />
        </div>
      )}
      {waiting > 0 && (
        <p className="text-sm text-foreground/60">
          {kcalText(waiting)} of it still to be sent.
        </p>
      )}
      {meals.length === 0 && (
        <p className="text-sm text-foreground/60">No meals logged.</p>
      )}
    </div>
  );
}

function LastDays({
  log,
  chosen,
  today,
  onChoose,
}: {
  log: LocalLog;
  chosen: Day;
  today: Day;
  onChoose: (day: Day) => void;
}) {
  return (
    <ul className={listCls}>
      {[0, 1, 2, 3, 4, 5, 6].map((n) => {
        const day = addDays(today, -n);
        return (
          <li key={day}>
            <button
              type="button"
              aria-current={day === chosen ? "date" : undefined}
              className="flex w-full items-center justify-between gap-3 p-3 text-left text-sm hover:bg-accent aria-[current]:bg-accent"
              onClick={() => onChoose(day)}
            >
              <span>{n === 0 ? "Today" : shortDay(day)}</span>
              <span className="font-medium">
                {covers(log, day)
                  ? ofGoal(totalOf(mealsOn(log, day)), goalOn(log.goals, day))
                  : "No data"}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function DayNav({
  day,
  today,
  onChoose,
}: {
  day: Day;
  today: Day;
  onChoose: (day: Day) => void;
}) {
  const cls =
    "rounded-md border p-2 hover:bg-accent disabled:opacity-30 [&>svg]:size-5";
  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        aria-label="Previous day"
        className={cls}
        onClick={() => onChoose(addDays(day, -1))}
      >
        <ChevronLeft aria-hidden="true" />
      </button>
      <h3 aria-live="polite" className="flex-1 text-center font-semibold">
        {day === today && "Today, "}
        {dayText(day)}
      </h3>
      <button
        type="button"
        aria-label="Next day"
        className={cls}
        disabled={day >= lastDay(today)}
        onClick={() => onChoose(addDays(day, 1))}
      >
        <ChevronRight aria-hidden="true" />
      </button>
    </div>
  );
}

function Content({ log, today }: { log: LocalLog; today: Day }) {
  const [chosen, setChosen] = useState<Day>(); // unset: today, also after 04:00
  const [adding, setAdding] = useState(false);
  const day = chosen ?? today;
  const first = addDays(today, -6);
  // The page's own request while the day is in it, else one more for that day.
  const recent = day >= first;
  const shown = useLog(recent ? first : day, recent ? addDays(today, 1) : day);
  const meals = shown.data ? mealsOn(shown.data, day).sort(bySlot) : [];
  const choose = (to: Day) => {
    setChosen(to === today ? undefined : to);
    setAdding(false);
  };

  return (
    <>
      <section aria-label="Day" className="space-y-4">
        <DayNav day={day} today={today} onChoose={choose} />
        {shown.data ? (
          <DayTotal log={shown.data} day={day} />
        ) : shown.isError ? (
          <p role="alert" className="text-sm">
            Could not load this day.
          </p>
        ) : (
          <p className="text-sm">Loading...</p>
        )}
        {meals.length > 0 && (
          <MealList
            meals={meals}
            today={today}
            offline={!!shown.data?.offline}
          />
        )}
        {adding && (
          <div className="rounded-lg border p-4">
            <LogMealForm key={day} on={chosen} />
          </div>
        )}
        <div className="flex gap-2">
          <button
            type="button"
            className={adding ? secondaryBtn : primaryBtn}
            aria-expanded={adding}
            onClick={() => setAdding(!adding)}
          >
            {adding ? "Close" : "Log meal"}
          </button>
          {day !== today && (
            <button
              type="button"
              className={secondaryBtn}
              onClick={() => choose(today)}
            >
              Today
            </button>
          )}
        </div>
      </section>

      <Section title="Last 7 days">
        <LastDays log={log} chosen={day} today={today} onChoose={choose} />
      </Section>

      <Section title="Favourites">
        {log.favourites.length > 0 ? (
          <FavouriteList favourites={log.favourites} offline={!!log.offline} />
        ) : (
          <p className="text-sm text-foreground/60">
            None. Tick "Save as favourite" when you log a meal.
          </p>
        )}
      </Section>

      {log.settings && (
        <Section title="Settings">
          <SettingsForm log={log} today={today} />
        </Section>
      )}
    </>
  );
}

export default function Page() {
  const today = dayAt(useNow());
  const { data: log, isError, refetch } = useWeek(today);
  return (
    <div className="max-w-2xl space-y-8">
      <div className="space-y-3">
        <h2 className="text-xl font-semibold">Food</h2>
        <CopyNote offline={log?.offline} />
        {log && <OffsetNotice log={log} />}
        {!log && !isError && <p className="text-sm">Loading...</p>}
        {!log && isError && (
          <>
            <p role="alert" className="text-sm">
              Could not load this page from the server.
            </p>
            <button
              type="button"
              className={secondaryBtn}
              onClick={() => void refetch()}
            >
              Retry
            </button>
          </>
        )}
      </div>
      {log && !log.settings && !log.offline && (
        <section
          aria-label="Set up"
          className="space-y-3 rounded-lg border border-neutral-900 p-4"
        >
          <h3 className="font-semibold">Set a goal and a reminder</h3>
          <SettingsForm log={log} today={today} />
        </section>
      )}
      {log && <Content log={log} today={today} />}
    </div>
  );
}
