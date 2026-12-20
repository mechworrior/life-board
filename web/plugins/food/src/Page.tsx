import {
  addDays,
  CopyNote,
  type Day,
  dayAt,
  dayText,
  lastDay,
  listCls,
  OffsetNotice,
  OpenForms,
  primaryBtn,
  secondaryBtn,
  shortDay,
  useHeldDay,
  useNow,
} from "@lifeboard/api-client";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { type ReactNode, type Ref, useRef, useState } from "react";
import {
  covers,
  firstOfWeek,
  type LocalLog,
  useOlderDay,
  useSaveSettings,
  useWeek,
} from "./api";
import { LogMealForm } from "./LogMealForm";
import { goalOn, kcalText, ofGoal, SLOTS, totalOf } from "./lib";
import { FavouriteList, MealList } from "./rows";
import { SettingsForm } from "./SettingsForm";

type Meal = LocalLog["meals"][number];

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3">
      <h3 tabIndex={-1} className="font-semibold outline-none">
        {title}
      </h3>
      {children}
    </section>
  );
}

const mealsOn = (log: LocalLog, day: Day) =>
  log.meals.filter((m) => m.day === day);

// The server has refused some for good; the tile leaves those out too.
const counted = (meals: Meal[]) =>
  totalOf(meals.filter((m) => m.unsent !== "refused"));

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
  const total = counted(meals);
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
  last,
  today,
  onChoose,
}: {
  log: LocalLog;
  chosen: Day;
  last: Day;
  today: Day;
  onChoose: (day: Day) => void;
}) {
  return (
    <ul className={listCls}>
      {[0, 1, 2, 3, 4, 5, 6].map((n) => {
        const day = addDays(last, -n);
        return (
          <li key={day}>
            <button
              type="button"
              aria-current={day === chosen ? "date" : undefined}
              className="flex w-full items-center justify-between gap-3 p-3 text-left text-sm hover:bg-accent aria-[current]:bg-accent"
              onClick={() => onChoose(day)}
            >
              <span>{day === today ? "Today" : shortDay(day)}</span>
              <span className="font-medium">
                {covers(log, day)
                  ? ofGoal(counted(mealsOn(log, day)), goalOn(log.goals, day))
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
  heading,
}: {
  day: Day;
  today: Day;
  onChoose: (day: Day) => void;
  heading: Ref<HTMLHeadingElement>;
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
      <h3
        ref={heading}
        tabIndex={-1}
        aria-live="polite"
        className="flex-1 text-center font-semibold outline-none"
      >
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

// What the page knows about the chosen day.
function DayLog({
  query,
  day,
  today,
}: {
  query: ReturnType<typeof useWeek>;
  day: Day;
  today: Day;
}) {
  const { data: log, isError, isPlaceholderData } = query;
  if (!log && isError)
    return (
      <p role="alert" className="text-sm">
        Could not load this day.
      </p>
    );
  if (!log || (isPlaceholderData && !covers(log, day)))
    return <p className="text-sm">Loading...</p>;
  const meals = mealsOn(log, day).sort(bySlot);
  return (
    <>
      <DayTotal log={log} day={day} />
      {meals.length > 0 && (
        <MealList meals={meals} today={today} offline={!!log.offline} />
      )}
    </>
  );
}

export default function Page() {
  const today = dayAt(useNow());
  const [held, count] = useHeldDay(today);
  const week = useWeek(held);
  const log = week.data;
  const [chosen, setChosen] = useState<Day>(); // unset: today, also after 04:00
  const [adding, setAdding] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  // For a save whose section then goes away, and the focus with it.
  const toDay = () => heading.current?.focus();
  // Today was chosen, perhaps while the page was held on the day before: follow the clock again.
  if (chosen === today && held === today) setChosen(undefined);
  const day = chosen ?? held;
  const recent = day >= firstOfWeek(held) && day <= addDays(held, 1);
  const older = useOlderDay(day, !recent);
  const choose = (to: Day) => {
    setChosen(to);
    setAdding(false);
  };

  return (
    <div className="max-w-2xl space-y-8">
      <div className="space-y-3">
        <h2 className="text-xl font-semibold">Food</h2>
        <CopyNote offline={log?.offline} />
        <OffsetNotice
          stored={log?.settings?.utc_offset_minutes}
          save={useSaveSettings()}
          offline={log?.offline !== undefined}
          onSaved={toDay}
        />
        {!log && week.isError && (
          <>
            <p role="alert" className="text-sm">
              Could not load this page from the server.
            </p>
            <button
              type="button"
              className={secondaryBtn}
              onClick={() => void week.refetch()}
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
          <SettingsForm log={log} today={today} onSaved={toDay} />
        </section>
      )}

      {/* Shown without a log too: a meal that is being typed or saved must outlive the change
          to a new week at 04:00, also when that can't be loaded. */}
      <section aria-label="Day" className="space-y-4">
        <DayNav day={day} today={today} onChoose={choose} heading={heading} />
        {!(recent && week.isError && !log) && (
          <OpenForms value={count}>
            <DayLog query={recent ? week : older} day={day} today={today} />
          </OpenForms>
        )}
        {adding && (
          <div className="rounded-lg border p-4">
            <LogMealForm on={chosen} />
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

      {log && (
        <OpenForms value={count}>
          <Section title="Last 7 days">
            <LastDays
              log={log}
              chosen={day}
              last={held}
              today={today}
              onChoose={choose}
            />
          </Section>

          <Section title="Favourites">
            {log.favourites.length > 0 ? (
              <FavouriteList
                favourites={log.favourites}
                offline={!!log.offline}
              />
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
        </OpenForms>
      )}
    </div>
  );
}
