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
import { type ReactNode, useState } from "react";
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

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3">
      <h3 className="font-semibold">{title}</h3>
      {children}
    </section>
  );
}

const workoutsIn = ({ log, monday }: Pick<Week, "log" | "monday">) =>
  log.workouts
    .filter((w) => weekOf(w.day) === monday)
    .sort(
      (a, b) =>
        a.day.localeCompare(b.day) ||
        Date.parse(a.created_at) - Date.parse(b.created_at),
    );

function Workouts(week: Week) {
  const workouts = workoutsIn(week);
  const known = covers(week.log, week.monday);
  return (
    <>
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
        />
      )}
    </>
  );
}

function WeekTotal({ log, monday }: Week) {
  if (!covers(log, monday)) return null;
  const workouts = workoutsIn({ log, monday });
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
function PastWeek(week: Week) {
  const { log, monday } = week;
  const [open, setOpen] = useState(false);
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        className="flex w-full items-center gap-3 p-3 text-left text-sm hover:bg-accent"
        onClick={() => setOpen(!open)}
      >
        <span className="min-w-0 flex-1">{weekText(monday)}</span>
        <span className="font-medium">
          {covers(log, monday)
            ? ofGoal(workoutsIn(week).length, weekGoal(log.goals, monday))
            : "No data"}
        </span>
        <ChevronDown
          aria-hidden="true"
          className={`size-4 shrink-0 ${open ? "rotate-180" : ""}`}
        />
      </button>
      {open && (
        <div className="space-y-3 px-3 pb-3">
          <Workouts {...week} />
        </div>
      )}
    </li>
  );
}

function Content({
  log,
  today,
  weeksBack,
  onEarlier,
}: {
  log: LocalLog;
  today: Day;
  weeksBack: number;
  onEarlier: () => void;
}) {
  const [adding, setAdding] = useState(false);
  const monday = weekOf(today);
  const thisWeek = { log, monday, today };
  const nextWeek = { log, monday: addWeeks(monday, 1), today };
  return (
    <>
      <section aria-label="This week" className="space-y-4">
        <div>
          <h3 className="font-semibold">This week</h3>
          <p className="text-sm text-foreground/60">{weekText(monday)}</p>
        </div>
        <WeekTotal {...thisWeek} />
        <Workouts {...thisWeek} />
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
      {workoutsIn(nextWeek).length > 0 && (
        <Section title="Next week">
          <Workouts {...nextWeek} />
        </Section>
      )}

      <Section title={`Last ${weeksBack} weeks`}>
        <ul className={listCls}>
          {Array.from({ length: weeksBack }, (_, n) => {
            const week = addWeeks(monday, -1 - n);
            return <PastWeek key={week} {...{ log, monday: week, today }} />;
          })}
        </ul>
        <button type="button" className={secondaryBtn} onClick={onEarlier}>
          Show earlier weeks
        </button>
      </Section>

      {log.settings && (
        <Section title="Settings">
          <SettingsForm log={log} monday={monday} />
        </Section>
      )}
    </>
  );
}

export default function Page() {
  const today = dayAt(useNow());
  const monday = weekOf(today);
  const [weeksBack, setWeeksBack] = useState(WEEKS_BACK);
  const { data: log, isError, refetch } = useLog(monday, weeksBack);
  return (
    <div className="max-w-2xl space-y-8">
      <div className="space-y-3">
        <h2 className="text-xl font-semibold">Fitness</h2>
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
          <h3 className="font-semibold">Set a weekly goal</h3>
          <SettingsForm log={log} monday={monday} />
        </section>
      )}
      {log && (
        <Content
          log={log}
          today={today}
          weeksBack={weeksBack}
          onEarlier={() => setWeeksBack(weeksBack + WEEKS_BACK)}
        />
      )}
    </div>
  );
}
