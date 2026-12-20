// The shared row functions of @lifeboard/api-client, for a plugin simpler than Library: rows of
// a few fields, and one request that returns them all. Library's own tests cover the rest.
import "fake-indexeddb/auto";
import {
  ApiError,
  clearOfflineData,
  editRow,
  enqueue,
  keepQueued,
  listQueue,
  type RowKind,
  readCopy,
  readRow,
  type SyncedRow,
  sendOrQueue,
  updateCopy,
  withUnsent,
} from "@lifeboard/api-client";
import { beforeEach, expect, it } from "vitest";

interface MealFields {
  name: string | null;
  kcal: number;
  deleted_at?: string | null;
}
type Meal = SyncedRow & MealFields;

const T0 = "2026-01-01T12:00:00.000Z";
const T1 = "2026-01-01T13:00:00.000Z";
const LATER = "2999-01-01T00:00:00.000Z";
const meal = (id: string, over: Partial<Meal> = {}): Meal => ({
  id,
  name: null,
  kcal: 500,
  deleted_at: null,
  updated_at: T0,
  ...over,
});

const server = new Map<string, Meal>();
let online = true;
const reach = () => {
  if (!online) throw new TypeError("Failed to fetch");
};

const MEALS: RowKind<Meal, MealFields> = {
  plugin: "food",
  kind: "meals",
  get: async (id) => {
    reach();
    const row = server.get(id);
    if (!row) throw new ApiError(404, null);
    return row;
  },
  put: async (id, body) => {
    reach();
    const row = server.get(id);
    if (row && row.updated_at >= body.updated_at) return row;
    server.set(id, { id, ...body });
    return { id, ...body };
  },
  fieldsOf: ({ name, kcal, deleted_at }) => ({ name, kcal, deleted_at }),
  toRow: (id, body) => ({ id, ...body }),
  label: (row) => row.name ?? undefined,
};

// What the form of a new row does.
const log = ({ id, ...body }: Meal) =>
  sendOrQueue({ plugin: "food", kind: "meals", id, body, label: "Meal" }, () =>
    MEALS.put(id, body, new AbortController().signal),
  );
const waiting = async () =>
  (await listQueue()).map((e) => [e.id, e.label, e.body] as const);

beforeEach(async () => {
  await clearOfflineData();
  server.clear();
  online = true;
});

it("an offline row is listed over the copy, corrected and deleted before it is sent", async () => {
  // GET /log, kept whole as one row of the copy.
  const log0 = { id: "log", meals: [meal("a")], goals: [] };
  await updateCopy("food/log", {
    put: [log0],
    remove: [],
    cursor: undefined,
    syncedAt: T0,
  });
  online = false;
  expect(await log(meal("b", { updated_at: T1 }))).toEqual({ queued: true });
  const shown = async () => {
    const { rows, syncedAt } = await readCopy<typeof log0>("food/log");
    return withUnsent(MEALS, rows[0].meals, { copiedAt: syncedAt });
  };
  expect(await shown()).toEqual([
    { ...meal("b", { updated_at: T1 }), unsent: "waiting" },
    meal("a"),
  ]);

  const fixed = await editRow(MEALS, "b", () => ({ name: "Soup", kcal: 300 }));
  expect(fixed.outcome).toBe("queued");
  expect(await readRow(MEALS, "b")).toEqual(fixed.row);
  const soup = { name: "Soup", kcal: 300, deleted_at: null };
  // One microsecond on, not the current time (ADR 0017).
  const updated_at = "2026-01-01T13:00:00.000001Z";
  expect(await waiting()).toEqual([["b", "Soup", { ...soup, updated_at }]]);

  await editRow(MEALS, "b", () => ({ deleted_at: T1 }));
  expect((await shown())[0]).toMatchObject({ id: "b", deleted_at: T1 });
  const again = await editRow(MEALS, "b", () => ({ kcal: 1 }));
  expect(again.outcome).toBe("deleted");
});

it("other plugins' and other kinds' entries are left out", async () => {
  const body = { name: null, kcal: 1, updated_at: T1 };
  const entry = { plugin: "food", kind: "meals", id: "a", label: "x", body };
  await enqueue({ ...entry, plugin: "library" });
  await enqueue({ ...entry, kind: "favourites" });
  expect(await withUnsent(MEALS, [meal("a")])).toEqual([meal("a")]);
});

it("an edit of a row on the server changes only its own fields", async () => {
  server.set("a", meal("a", { name: "Rice" }));
  const { outcome, row } = await editRow(MEALS, "a", () => ({ kcal: 900 }));
  expect(outcome).toBe("saved");
  expect(row).toMatchObject({ name: "Rice", kcal: 900 });
  expect(server.get("a")).toEqual(row);
});

it("an edit is newer than the row it changes, even with a slow clock", async () => {
  server.set("a", meal("a", { updated_at: LATER }));
  const { outcome, row } = await editRow(MEALS, "a", () => ({ kcal: 900 }));
  expect(outcome).toBe("saved");
  expect(row.updated_at).toBe("2999-01-01T00:00:00.001Z");
});

it("a row on the server can't be edited or read without it", async () => {
  server.set("a", meal("a"));
  online = false;
  await expect(editRow(MEALS, "a", () => ({ kcal: 1 }))).rejects.toThrow(
    TypeError,
  );
  await expect(readRow(MEALS, "a")).rejects.toThrow(TypeError);
  expect(await listQueue()).toEqual([]);
});

it("an entry that lost shows only while the copy is older than its loss", async () => {
  online = false;
  await log(meal("b", { updated_at: T1 }));
  const [{ seq }] = await listQueue();
  await keepQueued(seq);
  const ids = async (copiedAt: string) =>
    (await withUnsent(MEALS, [], { copiedAt })).map((r) => [r.id, r.unsent]);
  expect(await ids(T0)).toEqual([["b", "refused"]]);
  expect(await ids(LATER)).toEqual([]);
  // The server's rows already have what won.
  expect(await withUnsent(MEALS, [])).toEqual([]);
});

it("a waiting version keeps what only the server knows about the row", async () => {
  const stamped: RowKind<Meal & { received_at?: string }, MealFields> = {
    ...MEALS,
    toRow: (id, body, known) => ({
      id,
      ...body,
      received_at: known?.received_at,
    }),
  };
  server.set("a", { ...meal("a"), received_at: T0 } as Meal);
  const { id, ...body } = meal("a", { kcal: 700, updated_at: T1 });
  await enqueue({ plugin: "food", kind: "meals", id, label: "Meal", body });
  const shown = { kcal: 700, received_at: T0 };
  expect(await readRow(stamped, "a")).toMatchObject(shown);
  const [listed] = await withUnsent(stamped, [...server.values()]);
  expect(listed).toMatchObject(shown);
  const { row } = await editRow(stamped, "a", () => ({ kcal: 800 }));
  expect(row).toMatchObject({ kcal: 800, received_at: T0 });
});

it("clearing the name keeps the entry's label", async () => {
  online = false;
  await log(meal("b", { updated_at: T1 }));
  await editRow(MEALS, "b", () => ({ name: "Soup" }));
  await editRow(MEALS, "b", () => ({ name: null }));
  expect((await waiting())[0][1]).toBe("Soup");
});
