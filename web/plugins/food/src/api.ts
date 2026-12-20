// Reading and saving Food's rows, with and without a connection (ADR 0017).
import type {
  Day,
  FoodFavouriteOut,
  FoodLog,
  FoodMealOut,
  FromCopy,
  LocalRow,
  RowKind,
  SyncedRow,
} from "@lifeboard/api-client";
import {
  addDays,
  askAgain,
  createApiClient,
  dayAt,
  deviceOffset,
  editRow,
  FALLBACK_MS,
  nextUpdatedAt,
  orOffline,
  readCopy,
  refreshCopy,
  sendOrQueue,
  unwrap,
  updateCopy,
  waitForServer,
  withUnsent,
} from "@lifeboard/api-client";
import {
  keepPreviousData,
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { mealText } from "./lib";

// Created per call so the current global fetch is used.
const api = () => createApiClient(window.location.origin);

// ---- the two kinds of rows that can wait in the queue ----

export type MealFields = Omit<FoodMealOut, "id" | "updated_at">;
export type FavouriteFields = Omit<FoodFavouriteOut, "id" | "updated_at">;

const fieldsOf = <Row extends SyncedRow>({
  id: _,
  updated_at: __,
  ...fields
}: Row) => fields;

export const MEALS: RowKind<FoodMealOut, MealFields> = {
  plugin: "food",
  kind: "meals", // the server's SyncHandler kind
  get: async (id, signal) =>
    unwrap(
      await api().GET("/api/food/meals/{meal_id}", {
        params: { path: { meal_id: id } },
        signal,
      }),
    ),
  put: async (id, body, signal) =>
    unwrap(
      await api().PUT("/api/food/meals/{meal_id}", {
        params: { path: { meal_id: id } },
        body,
        signal,
      }),
    ),
  fieldsOf,
  toRow: (id, body) => ({ id, ...body }),
  label: mealText,
};

export const FAVOURITES: RowKind<FoodFavouriteOut, FavouriteFields> = {
  plugin: "food",
  kind: "favourites",
  get: async (id, signal) =>
    unwrap(
      await api().GET("/api/food/favourites/{favourite_id}", {
        params: { path: { favourite_id: id } },
        signal,
      }),
    ),
  put: async (id, body, signal) =>
    unwrap(
      await api().PUT("/api/food/favourites/{favourite_id}", {
        params: { path: { favourite_id: id } },
        body,
        signal,
      }),
    ),
  fieldsOf,
  toRow: (id, body) => ({ id, ...body }),
  label: (row) => `Favourite: ${row.name}`,
};

// ---- the log ----

const getLog = async (start: Day, end: Day, signal: AbortSignal) =>
  unwrap(
    await api().GET("/api/food/log", {
      params: { query: { start, end } },
      signal,
    }),
  );

/** What this device knows. `start` and `end` are the days it is complete for. */
export type LocalLog = Omit<FoodLog, "meals" | "favourites"> & {
  meals: LocalRow<FoodMealOut>[];
  favourites: LocalRow<FoodFavouriteOut>[];
} & FromCopy;

export const covers = (log: LocalLog, day: Day) =>
  day >= log.start && day <= log.end;

const COPY = "food/log";
const COPY_DAYS = 14;
const PULL_TIMEOUT_MS = 20_000;

/** Replaces the copy; the shell calls it (WebPlugin.pullOffline). It holds the last 14 days, and
 * tomorrow, so it is still good on the day after it was made. */
export async function pullLog() {
  const today = dayAt();
  const copiedAt = new Date().toISOString();
  const log = await getLog(
    addDays(today, 1 - COPY_DAYS),
    addDays(today, 1),
    AbortSignal.timeout(PULL_TIMEOUT_MS),
  );
  await updateCopy(COPY, {
    put: [{ id: "log", ...log }],
    remove: [],
    cursor: undefined,
    syncedAt: copiedAt,
  });
}

const NO_COPY: FoodLog = {
  start: "",
  end: "",
  meals: [],
  favourites: [],
  goals: [],
  settings: null,
};

async function readLog(start: Day, end: Day): Promise<LocalLog> {
  // With the rows that wait here on top, by id, so none counts twice.
  async function local(log: FoodLog, copy?: { copiedAt?: string }) {
    const meals = await withUnsent(MEALS, log.meals, copy);
    const favourites = await withUnsent(FAVOURITES, log.favourites, copy);
    return {
      ...log,
      meals: meals.filter(
        (m) => !m.deleted_at && m.day >= start && m.day <= end,
      ),
      favourites: favourites
        .filter((f) => !f.deleted_at)
        .sort((a, b) => a.name.localeCompare(b.name)),
      offline: copy,
    };
  }
  return orOffline(
    async (signal) => local(await getLog(start, end, signal)),
    async () => {
      const { rows, syncedAt } = await readCopy<FoodLog>(COPY);
      return local(rows[0] ?? NO_COPY, { copiedAt: syncedAt });
    },
  );
}

const logOptions = (start: Day, end: Day) => ({
  queryKey: ["food", "log", start, end],
  networkMode: "always" as const, // offline: answer from the copy
  ...askAgain,
  queryFn: () => readLog(start, end),
});

export const firstOfWeek = (today: Day) => addDays(today, -6);

/** The last 7 days and tomorrow: what the page opens with and the form needs. At 04:00 the week
 * before stays until the new one is there; ask `covers` which days it knows. */
export const useWeek = (today: Day) =>
  useQuery({
    ...logOptions(firstOfWeek(today), addDays(today, 1)),
    placeholderData: keepPreviousData,
  });

/** One day that is not in the week. */
export const useOlderDay = (day: Day, enabled: boolean) =>
  useQuery({ ...logOptions(day, day), enabled });

/** The meals this device has not sent yet. */
export function useUnsentMeals() {
  const { data } = useQuery({
    queryKey: ["food", "unsent"],
    networkMode: "always",
    queryFn: () => withUnsent(MEALS, []),
    // One that a form is still sending may have been left by an app that was closed.
    refetchInterval: (q) =>
      q.state.data?.some((m) => m.unsent === "sending") ? 1000 : false,
  });
  return (data ?? []).filter((m) => !m.deleted_at);
}

// ---- saving ----

// Not awaited by the saves: a slow refetch must not keep them pending.
const refetch = (qc: QueryClient) =>
  void qc.invalidateQueries({ queryKey: ["food"] });

const save = <Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
  fields: Fields,
) => {
  const body = { ...fields, updated_at: new Date().toISOString() };
  const label = kind.label(kind.toRow(id, body)) ?? "";
  return sendOrQueue(
    { plugin: kind.plugin, kind: kind.kind, id, body, label },
    () => kind.put(id, body, waitForServer(FALLBACK_MS)),
  );
};

export interface NewMeal {
  id: string;
  fields: MealFields;
  favourite?: { id: string; fields: FavouriteFields }; // saved along with it
}

/** Saves a new meal, or queues it when the server can't be reached. */
export function useSaveMeal() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always", // offline: queue now, don't wait for a connection
    mutationFn: async ({ id, fields, favourite }: NewMeal) => {
      const meal = await save(MEALS, id, fields);
      // The meal is safe by now, so a favourite that fails must not look like a lost meal.
      const favouriteFailed =
        !!favourite &&
        (await save(FAVOURITES, favourite.id, favourite.fields).then(
          () => false,
          () => true,
        ));
      return { queued: "queued" in meal, favouriteFailed };
    },
    // What was queued is followed by a pull of its own, once it is sent.
    onSuccess: ({ queued }) => queued || refreshCopy(pullLog),
    onSettled: () => refetch(qc),
  });
}

/** Edits or deletes an existing row; editRow says what becomes of it. */
export function useEditRow<Row extends SyncedRow, Fields extends object>(
  kind: RowKind<Row, Fields>,
  id: string,
) {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: (changes: Partial<Fields>) => editRow(kind, id, () => changes),
    onSuccess: ({ outcome }) => outcome === "queued" || refreshCopy(pullLog),
    onSettled: () => refetch(qc),
  });
}

export interface SettingsChange {
  goal?: { id: string; kcal: number | null }; // counts from today on
  dinner_from?: string | null;
  utc_offset_minutes?: number;
}

const SAVE_TIMEOUT_MS = 20_000;

/** Saves what changed in the goal and the settings. Needs a connection: it reads them again
 * first, so a change made on another device stays. */
export function useSaveSettings() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    mutationFn: async ({ goal, ...settings }: SettingsChange) => {
      const signal = AbortSignal.timeout(SAVE_TIMEOUT_MS);
      const today = dayAt();
      const now = await getLog(today, today, signal);
      let { goals } = now;
      if (goal) {
        // After every goal from the same day, or an earlier one would go on counting.
        const updated_at = now.goals
          .filter((g) => g.from_day === today)
          .map((g) => nextUpdatedAt(g.updated_at))
          .concat(new Date().toISOString())
          .sort()
          .at(-1) as string;
        const saved = unwrap(
          await api().PUT("/api/food/goals/{goal_id}", {
            params: { path: { goal_id: goal.id } },
            body: {
              from_day: today,
              kcal: goal.kcal,
              created_at: updated_at,
              updated_at,
            },
            signal,
          }),
        );
        goals = [...goals.filter((g) => g.id !== saved.id), saved];
      }
      if (now.settings && Object.keys(settings).length === 0)
        return { goals, settings: now.settings };
      const { dinner_from, utc_offset_minutes } = now.settings ?? {
        dinner_from: null,
        utc_offset_minutes: deviceOffset(),
      };
      const updated_at = now.settings
        ? nextUpdatedAt(now.settings.updated_at)
        : new Date().toISOString();
      const saved = unwrap(
        await api().PUT("/api/food/settings", {
          body: { dinner_from, utc_offset_minutes, ...settings, updated_at },
          signal,
        }),
      );
      return { goals, settings: saved };
    },
    onSuccess: (now) => {
      // Shown at once: the form lets go of what was typed, and must not fall back to the old.
      qc.setQueriesData<LocalLog>(
        { queryKey: ["food", "log"] },
        (log) => log && { ...log, ...now },
      );
      refreshCopy(pullLog);
    },
    onSettled: () => refetch(qc),
  });
}
