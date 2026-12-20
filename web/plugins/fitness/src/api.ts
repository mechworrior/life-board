// Reading and saving Fitness's rows, with and without a connection (ADR 0017).
import type {
  Day,
  FitnessLog,
  FitnessWorkoutOut,
  FromCopy,
  LocalRow,
  RowKind,
} from "@lifeboard/api-client";
import {
  askAgain,
  createApiClient,
  dayAt,
  deviceOffset,
  editRow,
  goalStart,
  nextUpdatedAt,
  orOffline,
  readCopy,
  refreshCopy,
  saveRow,
  unwrap,
  updateCopy,
  withUnsent,
} from "@lifeboard/api-client";
import {
  keepPreviousData,
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useRef } from "react";
import { addWeeks, sundayOf, weekOf, workoutText } from "./lib";

// Created per call so the current global fetch is used.
const api = () => createApiClient(window.location.origin);

export type WorkoutFields = Omit<FitnessWorkoutOut, "id" | "updated_at">;

export const WORKOUTS: RowKind<FitnessWorkoutOut, WorkoutFields> = {
  plugin: "fitness",
  kind: "workouts", // the server's SyncHandler kind
  get: async (id, signal) =>
    unwrap(
      await api().GET("/api/fitness/workouts/{workout_id}", {
        params: { path: { workout_id: id } },
        signal,
      }),
    ),
  put: async (id, body, signal) =>
    unwrap(
      await api().PUT("/api/fitness/workouts/{workout_id}", {
        params: { path: { workout_id: id } },
        body,
        signal,
      }),
    ),
  fieldsOf: ({ id: _, updated_at: __, ...fields }) => fields,
  toRow: (id, body) => ({ id, ...body }),
  label: workoutText,
};

// ---- the log ----

const getLog = async (start: Day, end: Day, signal: AbortSignal) =>
  unwrap(
    await api().GET("/api/fitness/log", {
      params: { query: { start, end } },
      signal,
    }),
  );

/** What this device knows. `start` and `end` are the days it is complete for. */
export type LocalLog = Omit<FitnessLog, "workouts"> & {
  workouts: LocalRow<FitnessWorkoutOut>[];
} & FromCopy;

export const covers = (log: LocalLog, monday: Day) =>
  monday >= log.start && sundayOf(monday) <= log.end;

export const WEEKS_BACK = 4;

// This week, the ones before it, and the next: tomorrow may be in that one, and a copy is then
// still good in the week after it was made.
const daysFor = (monday: Day, weeksBack: number): [start: Day, end: Day] => [
  addWeeks(monday, -weeksBack),
  sundayOf(addWeeks(monday, 1)),
];

const COPY = "fitness/log";
const PULL_TIMEOUT_MS = 20_000;

/** Replaces the copy; the shell calls it (WebPlugin.pullOffline). */
export async function pullLog() {
  const copiedAt = new Date().toISOString();
  const log = await getLog(
    ...daysFor(weekOf(dayAt()), WEEKS_BACK),
    AbortSignal.timeout(PULL_TIMEOUT_MS),
  );
  await updateCopy(COPY, {
    put: [{ id: "log", ...log }],
    remove: [],
    cursor: undefined,
    syncedAt: copiedAt,
  });
}

const NO_COPY: FitnessLog = {
  start: "",
  end: "",
  workouts: [],
  goals: [],
  settings: null,
};

async function readLog(start: Day, end: Day): Promise<LocalLog> {
  // With the rows that wait here on top, by id, so none counts twice.
  async function local(log: FitnessLog, copy?: { copiedAt?: string }) {
    const workouts = await withUnsent(WORKOUTS, log.workouts, copy);
    return {
      ...log,
      workouts: workouts.filter(
        (w) => !w.deleted_at && w.day >= start && w.day <= end,
      ),
      offline: copy,
    };
  }
  return orOffline(
    async (signal) => local(await getLog(start, end, signal)),
    async () => {
      const { rows, syncedAt } = await readCopy<FitnessLog>(COPY);
      return local(rows[0] ?? NO_COPY, { copiedAt: syncedAt });
    },
  );
}

/** The log from some weeks before `monday` to the end of the week after it. */
export function useLog(monday: Day, weeksBack = WEEKS_BACK) {
  const [start, end] = daysFor(monday, weeksBack);
  const query = useQuery({
    queryKey: ["fitness", "log", start, end],
    networkMode: "always", // offline: answer from the copy
    ...askAgain,
    placeholderData: keepPreviousData,
    queryFn: () => readLog(start, end),
  });
  // The last answer stays when other weeks are asked for, also if that fails: an open form must
  // not go when a new week starts. covers() knows which weeks are in it.
  const last = useRef<LocalLog>(undefined);
  if (query.data) last.current = query.data;
  const { isError, refetch } = query;
  return { data: last.current, isError, refetch };
}

/** The workouts this device has not sent yet. */
export function useUnsentWorkouts() {
  const { data } = useQuery({
    queryKey: ["fitness", "unsent"],
    networkMode: "always",
    queryFn: () => withUnsent(WORKOUTS, []),
    // One that a form is still sending may have been left by an app that was closed.
    refetchInterval: (q) =>
      q.state.data?.some((w) => w.unsent === "sending") ? 1000 : false,
  });
  return (data ?? []).filter((w) => !w.deleted_at);
}

// ---- saving ----

// Not awaited by the saves: a slow refetch must not keep them pending.
const refetch = (qc: QueryClient) =>
  void qc.invalidateQueries({ queryKey: ["fitness"] });

/** Saves a new workout, or queues it when the server can't be reached. */
export function useSaveWorkout() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: queue now, don't wait for a connection
    mutationFn: ({ id, fields }: { id: string; fields: WorkoutFields }) =>
      saveRow(WORKOUTS, id, fields),
    // What was queued is followed by a pull of its own, once it is sent.
    onSuccess: (result) => "queued" in result || refreshCopy(pullLog),
    onSettled: () => refetch(qc),
  });
}

/** Edits or deletes an existing workout; editRow says what becomes of it. */
export function useEditWorkout(id: string) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: (changes: Partial<WorkoutFields>) =>
      editRow(WORKOUTS, id, () => changes),
    onSuccess: ({ outcome }) => outcome === "queued" || refreshCopy(pullLog),
    onSettled: () => refetch(qc),
  });
}

export interface SettingsChange {
  goal?: { id: string; per_week: number | null }; // counts from this week on
  utc_offset_minutes?: number;
}

const SAVE_TIMEOUT_MS = 20_000;

/** Saves what changed in the goal and the settings. Needs a connection: it reads them again
 * first, so a change made on another device stays. */
export function useSaveSettings() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async ({ goal, utc_offset_minutes }: SettingsChange) => {
      const signal = AbortSignal.timeout(SAVE_TIMEOUT_MS);
      const today = dayAt();
      let { goals, settings } = await getLog(today, today, signal);
      if (goal) {
        // The week goes by its Sunday, so it must come after every goal up to that day.
        const start = goalStart(goals, today, sundayOf(weekOf(today)));
        const saved = unwrap(
          await api().PUT("/api/fitness/goals/{goal_id}", {
            params: { path: { goal_id: goal.id } },
            body: {
              ...start,
              per_week: goal.per_week,
              created_at: start.updated_at,
            },
            signal,
          }),
        );
        goals = [...goals.filter((g) => g.id !== saved.id), saved];
      }
      if (!settings || utc_offset_minutes !== undefined)
        settings = unwrap(
          await api().PUT("/api/fitness/settings", {
            body: {
              utc_offset_minutes: utc_offset_minutes ?? deviceOffset(),
              updated_at: settings
                ? nextUpdatedAt(settings.updated_at)
                : new Date().toISOString(),
            },
            signal,
          }),
        );
      return { goals, settings };
    },
    onSuccess: (now) => {
      // Shown at once: the form lets go of what was typed, and must not fall back to the old.
      qc.setQueriesData<LocalLog>(
        { queryKey: ["fitness", "log"] },
        (log) => log && { ...log, ...now },
      );
      refreshCopy(pullLog);
    },
    onSettled: () => refetch(qc),
  });
}
