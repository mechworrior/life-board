// The photo queue: what is kept on the device, and what each answer of the server does to it.
// Like photo-strip.test.tsx, it checks the form where the app builds it, not in the Request:
// jsdom's FormData and Blob do not survive Node 24's undici.
import "fake-indexeddb/auto";
import {
  clearOfflineData,
  countFiles,
  enqueue,
  keepQueued,
  listFiles,
  listQueue,
  sendQueue,
  UNAUTHORIZED_EVENT,
} from "@lifeboard/api-client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { queueKey } from "./offline";
import {
  MAX_QUEUED,
  MAX_QUEUED_BYTES,
  queuePhoto,
  removeWaitingPhoto,
  sendWaitingPhotos,
  waitingPhotos,
} from "./photo-queue";
import { PhotoError } from "./photos";
import { syncLibrary } from "./sync";

const ITEM = "11111111-1111-4111-8111-111111111111";
const OTHER = "22222222-2222-4222-8222-222222222222";
const id = (n: number) =>
  `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const jpeg = (size = 5) =>
  new Blob([new Uint8Array(size)], { type: "image/jpeg" });

let posts: { path: string; id: string | undefined }[];
let appended: [string, unknown][];
let answers: (path: string) => Response | Promise<Response>;

function server(answer: typeof answers) {
  answers = answer;
  posts = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    const path = new URL(req.url).pathname;
    if (req.method === "POST" && path.endsWith("/photos")) {
      posts.push({
        path,
        id: [...appended].reverse().find(([k]) => k === "id")?.[1] as
          | string
          | undefined,
      });
      return answers(path);
    }
    return Response.json({}, { status: 404 });
  }) as unknown as typeof fetch;
}
const created = () => Response.json({ id: "x" }, { status: 201 });

beforeEach(async () => {
  await clearOfflineData();
  appended = [];
  const append = FormData.prototype.append;
  vi.spyOn(FormData.prototype, "append").mockImplementation(function (
    this: FormData,
    ...args: unknown[]
  ) {
    appended.push([args[0] as string, args[1]]);
    return (append as (...a: unknown[]) => void).apply(this, args);
  });
});
afterEach(() => vi.restoreAllMocks());

describe("keeping photos on the device", () => {
  it("keeps the resized photo as a Blob, oldest first, with the item it belongs to", async () => {
    await queuePhoto(ITEM, "Frieren", jpeg(7), id(1));
    await queuePhoto(OTHER, "Himmel", jpeg(3), id(2));
    const [first, second] = await waitingPhotos();
    expect([first.id, first.parent, first.label, first.blob.size]).toEqual([
      id(1),
      ITEM,
      "Frieren",
      7,
    ]);
    expect(first.blob.type).toBe("image/jpeg");
    expect([second.id, second.parent]).toEqual([id(2), OTHER]);
    expect(await countFiles()).toBe(2);
  });

  it("refuses the 21st photo with a message, and keeps the 20", async () => {
    for (let n = 1; n <= MAX_QUEUED; n++)
      await queuePhoto(ITEM, "t", jpeg(), id(n));
    await expect(queuePhoto(OTHER, "t", jpeg(), id(99))).rejects.toThrow(
      PhotoError,
    );
    await expect(queuePhoto(OTHER, "t", jpeg(), id(99))).rejects.toThrow(
      /20 photos are already waiting/,
    );
    expect(await countFiles()).toBe(MAX_QUEUED);
  });

  it("refuses a photo that would take the waiting ones past 50 MB", async () => {
    const big = jpeg(MAX_QUEUED_BYTES - 10);
    await queuePhoto(ITEM, "t", big, id(1));
    await queuePhoto(ITEM, "t", jpeg(10), id(2)); // exactly the limit
    await expect(queuePhoto(ITEM, "t", jpeg(1), id(3))).rejects.toThrow(
      /50 MB/,
    );
    expect(await countFiles()).toBe(2);
  });

  it("removing a waiting photo deletes it from the device", async () => {
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await queuePhoto(ITEM, "t", jpeg(), id(2));
    await removeWaitingPhoto(id(1));
    expect((await waitingPhotos()).map((w) => w.id)).toEqual([id(2)]);
  });

  it("is cleared with everything else when the user signs out", async () => {
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await clearOfflineData();
    expect(await listFiles("library")).toEqual([]);
  });
});

describe("sending the waiting photos", () => {
  it("sends each with its own id, oldest first, and takes it off the device", async () => {
    server(created);
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await queuePhoto(OTHER, "t", jpeg(), id(2));
    await sendWaitingPhotos();
    expect(posts.map((p) => [p.path, p.id])).toEqual([
      [`/api/library/items/${ITEM}/photos`, id(1)],
      [`/api/library/items/${OTHER}/photos`, id(2)],
    ]);
    expect(await waitingPhotos()).toEqual([]);
  });

  it("a 200 (already there after a lost answer) is as good as a 201", async () => {
    server(() => Response.json({ id: id(1) }, { status: 200 }));
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await sendWaitingPhotos();
    expect(await waitingPhotos()).toEqual([]);
  });

  it("keeps the photo and asks for another round when there is no answer", async () => {
    server(() => {
      throw new TypeError("Failed to fetch");
    });
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await expect(sendWaitingPhotos()).rejects.toMatchObject({ status: 503 });
    expect((await waitingPhotos()).map((w) => [w.id, w.error])).toEqual([
      [id(1), undefined],
    ]);
  });

  it("keeps the photo and asks for another round on a 5xx", async () => {
    server(() => Response.json({ detail: "boom" }, { status: 500 }));
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await expect(sendWaitingPhotos()).rejects.toMatchObject({ status: 503 });
    expect((await waitingPhotos())[0].error).toBeUndefined();
  });

  it.each([408, 429])(
    "keeps the photo unmarked and asks for another round on a %i",
    async (status) => {
      server(() => Response.json({ detail: "slow down" }, { status }));
      await queuePhoto(ITEM, "t", jpeg(), id(1));
      await expect(sendWaitingPhotos()).rejects.toMatchObject({ status: 503 });
      expect((await waitingPhotos())[0].error).toBeUndefined();
      server(created); // the next round gets through
      await sendWaitingPhotos();
      expect(await waitingPhotos()).toEqual([]);
    },
  );

  it("keeps a photo the server refuses, with the reason, and goes on with the others", async () => {
    server((path) =>
      path.includes(ITEM)
        ? Response.json(
            { detail: "an item holds at most 20 photos" },
            { status: 409 },
          )
        : created(),
    );
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await queuePhoto(OTHER, "t", jpeg(), id(2));
    await sendWaitingPhotos(); // nothing to retry: no throw
    const left = await waitingPhotos();
    expect(left.map((w) => w.id)).toEqual([id(1)]);
    expect(left[0].error).toBe(
      "The server refused the photo: an item holds at most 20 photos.",
    );
  });

  it.each([
    [404, { detail: "item not found" }, /no such item/],
    [413, { detail: "too large" }, /too large/],
    [422, { detail: "not a valid JPEG" }, /not a valid JPEG/],
    [400, undefined, /\(400\)/],
  ])("a %i stays visible with a reason", async (status, body, text) => {
    server(() => Response.json(body ?? {}, { status }));
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await sendWaitingPhotos();
    expect((await waitingPhotos())[0].error).toMatch(text);
  });

  it("does not send a refused photo again by itself", async () => {
    server(() => Response.json({ detail: "x" }, { status: 422 }));
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await sendWaitingPhotos();
    await sendWaitingPhotos();
    expect(posts).toHaveLength(1);
  });

  it("stops at a 401 and keeps everything, quietly", async () => {
    const unauthorized = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, unauthorized);
    server(() => new Response(null, { status: 401 }));
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await queuePhoto(ITEM, "t", jpeg(), id(2));
    await sendWaitingPhotos(); // sign-in sends again; no retry timer
    window.removeEventListener(UNAUTHORIZED_EVENT, unauthorized);
    expect(posts).toHaveLength(1);
    expect(unauthorized).toHaveBeenCalled();
    expect((await waitingPhotos()).map((w) => w.error)).toEqual([
      undefined,
      undefined,
    ]);
  });

  it("waits for the item to be sent first", async () => {
    server(created);
    await enqueue({
      ...queueKey(ITEM),
      body: { updated_at: "2026-01-01T00:00:00.000Z" },
      label: "Frieren",
    });
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await queuePhoto(OTHER, "t", jpeg(), id(2)); // another item, nothing waits for it
    await expect(sendWaitingPhotos()).rejects.toMatchObject({ status: 503 });
    expect(posts.map((p) => p.id)).toEqual([id(2)]);
    expect((await waitingPhotos()).map((w) => w.id)).toEqual([id(1)]);
  });

  it("leaves a photo whose item the server refused, and sends it once that item lost to a newer row", async () => {
    server(created);
    const plain = globalThis.fetch;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) =>
      new URL((input as Request).url).pathname === "/api/sync"
        ? Response.json({ results: [{ status: "refused", detail: "nope" }] })
        : plain(input),
    ) as unknown as typeof fetch;
    await enqueue({
      ...queueKey(ITEM),
      body: { updated_at: "2026-01-01T00:00:00.000Z" },
      label: "Frieren",
    });
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await sendQueue(); // the item is refused and stays in the queue with its reason
    await sendWaitingPhotos(); // no timer helps: nothing is sent, nothing is asked again
    expect(posts).toHaveLength(0);
    const [entry] = await listQueue();
    expect(entry.error).toBe("nope");

    await keepQueued(entry.seq); // it lost to a newer row: the server has the item
    await sendWaitingPhotos();
    expect(posts).toHaveLength(1);
    expect(await waitingPhotos()).toEqual([]);
  });

  it("syncLibrary sends the photos and reports a failure of either part", async () => {
    server(() => {
      throw new TypeError("Failed to fetch");
    });
    await queuePhoto(ITEM, "t", jpeg(), id(1));
    await expect(syncLibrary()).rejects.toMatchObject({ status: 503 });
  });
});
