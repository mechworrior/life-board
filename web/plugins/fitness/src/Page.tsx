import {
  CopyNote,
  type Day,
  dayAt,
  listCls,
  primaryBtn,
  secondaryBtn,
  useNow,
} from "@lifeboard/api-client";
import { ChevronDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { covers, type LocalLog, useLog, WEEKS_BACK } from "./api";
import { LogWorkoutForm } from "./LogWorkoutForm";
import { addWeeks, ofGoal, weekGoal, weekOf, weekText } from "./lib";
import { WorkoutList } from "./rows";
import { OffsetNotice, SettingsForm } from "./SettingsForm";

interface Week {
  log: LocalLog;
  monday: Day;
  today: Day;
}

const workoutsIn = ({ log, monday }: Pick<Week, "log" | "monday">) =>
  log.workouts
    .filter((w) => weekOf(w.day) === monday)
    .sort(
      (a, b) =>
        a.day.localeCompare(b.day) ||
        Date.parse(a.created_at) - Date.parse(b.created_at),
    );

/** What counts: not a workout that the server has refused. */
const doneIn = (week: Pick<Week, "log" | "monday">) =>
  workoutsIn(week).filter((w) => w.unsent !== "refused");

function Workouts({
  onOpen,
  onGone,
  ...week
}: Week & {
  onOpen: (change: 1 | -1) => void; // see WorkoutList
  onGone: () => void; // the workout that had the focus is no longer in this week
}) {
  const workouts = workoutsIn(week);
  const known = covers(week.log, week.monday);
  const hadFocus = useRef(false);
  const ids = workouts.map((w) => w.id).join();
  // biome-ignore lint/correctness/useExhaustiveDependencies: when the list has changed
  useEffect(() => {
    if (hadFocus.current && document.activeElement === document.body) onGone();
  }, [ids]);
  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: it only notes where the focus is
    <div
      className="space-y-3"
      onFocus={() => {
        hadFocus.current = true;
      }}
      onBlur={(e) => {
        // Without a next element the one that had the focus may have been removed.
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget))
          hadFocus.current = false;
      }}
    >
      {!known && (
        // An empty week would read as "nothing done".
        <p className="text-sm">
          This week is not in the copy on this device
          {workouts.length > 0 && "; only workouts still to be sent are shown"}.
        </p>
      )}
      {known && workouts.length === 0 && (
        <p className="text-sm text-foreground/60">No workouts logged.</p>
      )}
      {workouts.length > 0 && (
        <WorkoutList
          workouts={workouts}
          today={week.today}
          offline={!!week.log.offline}
          onOpen={onOpen}
        />
      )}
    </div>
  );
}

function WeekTotal({ log, monday }: Week) {
  if (!covers(log, monday)) return null;
  const workouts = doneIn({ log, monday });
  const goal = weekGoal(log.goals, monday);
  const waiting = workouts.filter((w) => w.unsent === "waiting").length;
  return (
    <div className="space-y-2">
      <p className="text-2xl font-semibold">{ofGoal(workouts.length, goal)}</p>
      {goal !== null && (
        <div
          aria-hidden="true"
          className="h-2 overflow-hidden rounded-full bg-neutral-200"
        >
          <div
            className="h-full bg-neutral-900"
            style={{
              width: `${Math.min(100, (100 * workouts.length) / goal)}%`,
            }}
          />
        </div>
      )}
      {waiting > 0 && (
        <p className="text-sm text-foreground/60">
          {waiting} still to be sent.
        </p>
      )}
    </div>
  );
}

/** One line, which opens to show the week's workouts. */
function PastWeek({
  onOpen,
  ...week
}: Week & { onOpen: (change: 1 | -1) => void }) {
  const { log, monday } = week;
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <li>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-3 p-3 text-left text-sm hover:bg-accent"
        onClick={() => setOpen(!open)}
      >
        <span className="min-w-0 flex-1">{weekText(monday)}</span>
        <span className="font-medium">
          {covers(log, monday)
            ? ofGoal(doneIn(week).length, weekGoal(log.goals, monday))
            : "No data"}
        </span>
        <ChevronDown
          aria-hidden="true"
          className={`size-4 shrink-0 ${open ? "rotate-180" : ""}`}
        />
      </button>
      {open && (
        <div className="px-3 pb-3">
          <Workouts
            {...week}
            onOpen={onOpen}
            onGone={() => button.current?.focus()}
          />
        </div>
      )}
    </li>
  );
}

/** `monday` is the week on top, `today` may already be in the next one: see Page. */
function Content({
  log,
  monday,
  today,
  weeksBack,
  onEarlier,
  onOpen,
}: Week & {
  weeksBack: number;
  onEarlier: () => void;
  onOpen: (change: 1 | -1) => void;
}) {
  const [adding, setAdding] = useState(false);
  const shown = { log, monday, today };
  const after = { log, monday: addWeeks(monday, 1), today };
  const titleOf = (week: Day) =>
    week === weekOf(today)
      ? "This week"
      : week > today
        ? "Next week"
        : "An earlier week";
  const title = titleOf(monday);

  const heading = useRef<HTMLHeadingElement>(null);
  const focusHeading = () => heading.current?.focus();
  const settingUp = !log.settings && !log.offline;
  const wasSettingUp = useRef(settingUp);
  useEffect(() => {
    // The form of the first visit is gone, and the focus with it.
    if (wasSettingUp.current && document.activeElement === document.body)
      heading.current?.focus();
    wasSettingUp.current = settingUp;
  }, [settingUp]);

  return (
    <>
      <section aria-label={title} className="space-y-4">
        <div>
          <h3
            ref={heading}
            tabIndex={-1}
            className="font-semibold outline-none"
          >
            {title}
          </h3>
          <p className="text-sm text-foreground/60">{weekText(monday)}</p>
        </div>
        <WeekTotal {...shown} />
        <Workouts {...shown} onGone={focusHeading} onOpen={onOpen} />
        {adding && (
          <div className="rounded-lg border p-4">
            <LogWorkoutForm />
          </div>
        )}
        <button
          type="button"
          className={adding ? secondaryBtn : primaryBtn}
          aria-expanded={adding}
          onClick={() => setAdding(!adding)}
        >
          {adding ? "Close" : "Log workout"}
        </button>
      </section>

      {/* On a Sunday a workout can have tomorrow's date. */}
      {workoutsIn(after).length > 0 && (
        <section aria-label={titleOf(after.monday)} className="space-y-3">
          <h3 className="font-semibold">{titleOf(after.monday)}</h3>
          <Workouts {...after} onOpen={onOpen} onGone={focusHeading} />
        </section>
      )}

      <section aria-label={`Last ${weeksBack} weeks`} className="space-y-3">
        <h3 className="font-semibold">Last {weeksBack} weeks</h3>
        <ul className={listCls}>
          {Array.from({ length: weeksBack }, (_, n) => {
            const week = addWeeks(monday, -1 - n);
            return (
              <PastWeek key={week} {...{ log, monday: week, today, onOpen }} />
            );
          })}
        </ul>
        <button type="button" className={secondaryBtn} onClick={onEarlier}>
          Show earlier weeks
        </button>
      </section>

      {log.settings && (
        <section aria-label="Settings" className="space-y-3">
          <h3 className="font-semibold">Settings</h3>
          <SettingsForm log={log} monday={weekOf(today)} />
        </section>
      )}
    </>
  );
}

export default function Page() {
  const today = dayAt(useNow());
  const [openForms, setOpenForms] = useState(0);
  // While a workout is being changed every list stays on its week, also when the next one starts:
  // moving the workout to another list would close its form.
  const held = useRef(today);
  if (openForms === 0) held.current = today;
  const monday = weekOf(held.current);
  const [weeksBack, setWeeksBack] = useState(WEEKS_BACK);
  const { data: log, isError, refetch } = useLog(monday, weeksBack);
  return (
    <div className="max-w-2xl space-y-8">
      <div className="space-y-3">
        <h2 className="text-xl font-semibold">Fitness</h2>
        <CopyNote offline={log?.offline} />
        {log && <OffsetNotice log={log} />}
        {!log && !isError && <p className="text-sm">Loading...</p>}
        {isError && (
          <>
            <p role="alert" className="text-sm">
              Could not {log ? "update" : "load"} this page from the server.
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
          <h3 className="font-semibold">Set a weekly goal</h3>
          <SettingsForm log={log} monday={weekOf(today)} />
        </section>
      )}
      {log && (
        <Content
          log={log}
          monday={monday}
          today={today}
          weeksBack={weeksBack}
          onOpen={(change) => setOpenForms((n) => n + change)}
          onEarlier={() => setWeeksBack(weeksBack + WEEKS_BACK)}
        />
      )}
    </div>
  );
}
