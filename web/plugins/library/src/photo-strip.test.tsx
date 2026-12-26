import "fake-indexeddb/auto";
import {
  clearOfflineData,
  discardQueued,
  enqueue,
  keepQueued,
  listFiles,
  listQueue,
  type PhotoOut,
  refuseFile,
  removeFile,
  sendQueue,
} from "@lifeboard/api-client";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { queueKey } from "./offline";
import { PhotoStrip } from "./PhotoStrip";
import { MAX_QUEUED, queuePhoto } from "./photo-queue";
import { makeItem, renderWithQuery } from "./test-utils";

vi.mock("./photos", async (original) => ({
  ...(await original<typeof import("./photos")>()),
  // jsdom has no canvas: the resize itself is tested in photos.test.ts.
  resizePhoto: vi.fn(async () => new Blob(["small"], { type: "image/jpeg" })),
}));

const ITEM = makeItem({ kind: "figure", title: "Frieren" });
const photo = (n: number, over: Partial<PhotoOut> = {}): PhotoOut => ({
  id: `p${n}`,
  item_id: ITEM.id,
  url: `/api/library/photos/p${n}`,
  content_type: "image/jpeg",
  width: 800,
  height: 600,
  bytes: 1000,
  sort_order: n,
  created_at: "2026-01-01T00:00:00Z",
  ...over,
});

interface Seen {
  method: string;
  path: string;
  csrf: string | null;
  contentType: string | null;
}

// What the app appended to a FormData: (field, file, file name). The test cannot read the file
// back out of the Request: it is built from jsdom's FormData and Blob, and Node 24's undici then
// serializes the file as empty (and Request.formData() asserts), though a browser, which has one
// implementation of all of them, sends it whole. So the form is checked where the app builds it.
type Appended = [string, Blob, string | undefined];
let appended: Appended[] = [];

// The server's photo routes, with the photos it holds; `fail` answers an upload instead.
function server(photos: PhotoOut[], fail?: () => Response | Promise<Response>) {
  const seen: Seen[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    const path = new URL(req.url).pathname;
    seen.push({
      method: req.method,
      path,
      csrf: req.headers.get("x-lifeboard-csrf"),
      contentType: req.headers.get("content-type"),
    });
    if (req.method === "GET" && path === "/api/library/photos")
      return Response.json({ photos });
    if (req.method === "POST") {
      if (fail) return fail();
      const added = photo(photos.length + 1);
      photos.push(added);
      return Response.json(added, { status: 201 });
    }
    if (req.method === "DELETE") {
      const id = path.split("/").pop();
      const at = photos.findIndex((p) => p.id === id);
      if (at >= 0) photos.splice(at, 1);
      return new Response(null, { status: 204 });
    }
    return Response.json({}, { status: 404 });
  }) as unknown as typeof fetch;
  return seen;
}

// The item is in the offline queue: the server has no row for it yet.
const itemWaits = () =>
  enqueue({
    ...queueKey(ITEM.id),
    body: { updated_at: "2026-01-01T00:00:00.000Z" },
    label: "Frieren",
  });

// The server refuses the item in POST /api/sync: its entry stays in the queue, with the reason.
const refuseItem = async () => {
  const plain = globalThis.fetch;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) =>
    new URL((input as Request).url).pathname === "/api/sync"
      ? Response.json({ results: [{ status: "refused", detail: "nope" }] })
      : plain(input),
  ) as unknown as typeof fetch;
  await sendQueue();
};

const choose = (files: File[]) =>
  fireEvent.change(screen.getByTestId("photo-input"), {
    target: { files },
  });

beforeEach(async () => {
  await clearOfflineData();
  // jsdom has no object URLs; the strip shows its own preview of a waiting photo.
  URL.createObjectURL = vi.fn(() => "blob:preview");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  appended = [];
  const append = FormData.prototype.append;
  vi.spyOn(FormData.prototype, "append").mockImplementation(function (
    this: FormData,
    ...args: unknown[]
  ) {
    appended.push([args[0], args[1], args[2]] as Appended);
    return (append as (...a: unknown[]) => void).apply(this, args);
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("PhotoStrip", () => {
  it("shows the item's photos and sends a new one as a multipart form", async () => {
    const held = [photo(1)];
    const seen = server(held);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    expect(await screen.findByAltText("Frieren (1 of 1)")).toBeInTheDocument();

    choose([new File(["raw"], "IMG_1.heic", { type: "image/heic" })]);

    expect(await screen.findByAltText("Frieren (2 of 2)")).toBeInTheDocument();
    const post = seen.find((s) => s.method === "POST");
    expect(post?.path).toBe(`/api/library/items/${ITEM.id}/photos`);
    expect(post?.csrf).toBe("1");
    expect(post?.contentType).toMatch(/^multipart\/form-data; boundary=/);
    expect(appended.map(([field]) => field)).toEqual(["id", "file"]);
    const [, sentId] = appended[0] as Appended;
    expect(sentId).toMatch(/^[0-9a-f-]{36}$/); // the photo's own id: a retry adds nothing
    const [field, sent, filename] = appended[1] as Appended;
    expect(field).toBe("file");
    expect(filename).toBe("photo.jpg");
    expect(sent.type).toBe("image/jpeg"); // the resized one, not the original
    expect(sent.size).toBe(5);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps a photo on the device when the server cannot be reached, and shows it as waiting", async () => {
    server([], () => {
      throw new TypeError("Failed to fetch");
    });
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
    expect(
      await screen.findByText(
        /kept on this device and will be sent when you are online/,
      ),
    ).toBeVisible();
    expect(await screen.findByText("Waiting to send")).toBeVisible();
    expect(screen.getByAltText("Frieren (waiting to send)")).toHaveAttribute(
      "src",
      "blob:preview",
    );
    expect(screen.queryByRole("alert")).toBeNull();
    const [kept] = await listFiles("library");
    expect([kept.parent, kept.blob.size, kept.blob.type]).toEqual([
      ITEM.id,
      5,
      "image/jpeg",
    ]);
    // The try that failed carried the id the queue keeps, so a retry is the same photo.
    expect(appended.find(([f]) => f === "id")?.[1]).toBe(kept.id);
  });

  it.each([500, 502, 503])(
    "keeps the photo too when the server answers %i",
    async (status) => {
      server([], () => Response.json({}, { status }));
      renderWithQuery(<PhotoStrip item={ITEM} />);
      choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
      expect(await screen.findByText("Waiting to send")).toBeVisible();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(await listFiles("library")).toHaveLength(1);
    },
  );

  it("does not keep a photo the server refused", async () => {
    server([], () => Response.json({ detail: "bad" }, { status: 422 }));
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(await listFiles("library")).toEqual([]);
  });

  it("shows why the server refused a photo", async () => {
    server([], () =>
      Response.json(
        { detail: "only JPEG, PNG and WebP photos are accepted" },
        { status: 422 },
      ),
    );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose([new File(["raw"], "a.svg", { type: "image/svg+xml" })]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "only JPEG, PNG and WebP photos are accepted",
    );
  });

  it("takes a photo for an item that still waits to be sent, without asking the server", async () => {
    const seen = server([]);
    await itemWaits();
    renderWithQuery(<PhotoStrip item={ITEM} unsent="waiting" />);
    expect(screen.getByRole("button", { name: "Add photo" })).toBeEnabled();
    expect(screen.getByText(/has not reached the server yet/)).toBeVisible();
    choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
    expect(await screen.findByText("Waiting to send")).toBeVisible();
    expect(seen.some((s) => s.method === "POST")).toBe(false);
    expect(await listFiles("library")).toHaveLength(1);
  });

  it("does not take a photo for an item the server refused", async () => {
    server([]);
    await itemWaits();
    await refuseItem();
    renderWithQuery(<PhotoStrip item={ITEM} unsent="refused" />);
    expect(await screen.findByText(/was not saved/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Add photo" })).toBeDisabled();
  });

  it("stops saying the item has not reached the server once it has, and keeps its photos", async () => {
    server([]);
    await itemWaits();
    await queuePhoto(
      ITEM.id,
      "Frieren",
      new Blob(["a"], { type: "image/jpeg" }),
      "a1",
    );
    // Opened while the item waited: the list said so.
    renderWithQuery(<PhotoStrip item={ITEM} unsent="waiting" />);
    expect(screen.getByText(/has not reached the server yet/)).toBeVisible();
    await screen.findByText("Waiting to send");

    await discardQueued((await listQueue())[0].seq); // sent: the entry leaves the queue
    await waitFor(() =>
      expect(screen.queryByText(/has not reached the server yet/)).toBeNull(),
    );
  });

  it("says the item was not saved when the server refuses it while the strip is open", async () => {
    server([]);
    await itemWaits();
    renderWithQuery(<PhotoStrip item={ITEM} unsent="waiting" />);
    await screen.findByText(/has not reached the server yet/);
    await refuseItem();
    expect(await screen.findByText(/was not saved/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Add photo" })).toBeDisabled();
  });

  it("treats an item that lost to a newer row as sent: its photos can go to the server", async () => {
    server([]);
    await itemWaits();
    renderWithQuery(<PhotoStrip item={ITEM} unsent="waiting" />);
    await screen.findByText(/has not reached the server yet/);
    await keepQueued((await listQueue())[0].seq);
    await waitFor(() =>
      expect(screen.queryByText(/has not reached the server yet/)).toBeNull(),
    );
  });

  it("shows a waiting photo of this item only, and removes it from the device after a confirmation", async () => {
    server([]);
    await queuePhoto(
      ITEM.id,
      "Frieren",
      new Blob(["a"], { type: "image/jpeg" }),
      "a1",
    );
    await queuePhoto(
      "other-item",
      "Other",
      new Blob(["b"], { type: "image/jpeg" }),
      "b1",
    );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    expect(await screen.findAllByText("Waiting to send")).toHaveLength(1);

    vi.mocked(window.confirm).mockReturnValueOnce(false);
    fireEvent.click(
      screen.getByRole("button", { name: "Remove photo 1, waiting to send" }),
    );
    expect(await listFiles("library")).toHaveLength(2);

    fireEvent.click(
      screen.getByRole("button", { name: "Remove photo 1, waiting to send" }),
    );
    await waitFor(() =>
      expect(screen.queryByText("Waiting to send")).toBeNull(),
    );
    expect((await listFiles("library")).map((f) => f.id)).toEqual(["b1"]);
  });

  it("shows the server's reason for a photo it would not take, and keeps it until it is removed", async () => {
    server([]);
    await queuePhoto(
      ITEM.id,
      "Frieren",
      new Blob(["a"], { type: "image/jpeg" }),
      "a1",
    );
    await refuseFile(
      "a1",
      "The server refused the photo: an item holds at most 20 photos.",
    );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    expect(
      await screen.findByText(
        /Not sent\. The server refused the photo: an item holds at most 20/,
      ),
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole("button", { name: "Remove photo 1, not sent" }),
    );
    await waitFor(() => expect(screen.queryByText(/Not sent/)).toBeNull());
    expect(await listFiles("library")).toEqual([]);
  });

  it("gives each Remove its own name, and a refused photo says it was not sent", async () => {
    server([photo(1)]);
    for (const id of ["a1", "a2"])
      await queuePhoto(
        ITEM.id,
        "Frieren",
        new Blob(["a"], { type: "image/jpeg" }),
        id,
      );
    await refuseFile("a2", "The server has no such item.");
    renderWithQuery(<PhotoStrip item={ITEM} />);
    // One photo is on the server: the waiting ones are the 2nd and 3rd of the strip.
    expect(
      await screen.findByRole("button", {
        name: "Remove photo 2, waiting to send",
      }),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Remove photo 3, not sent" }),
    ).toBeVisible();
    expect(screen.getAllByAltText("Frieren (waiting to send)")).toHaveLength(1);
    expect(screen.getAllByAltText("Frieren (not sent)")).toHaveLength(1);
  });

  it("announces that a waiting photo was not sent", async () => {
    server([]);
    await queuePhoto(
      ITEM.id,
      "Frieren",
      new Blob(["a"], { type: "image/jpeg" }),
      "a1",
    );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    const state = await screen.findByText("Waiting to send");
    expect(state).toHaveAttribute("role", "status");
    await refuseFile("a1", "The server has no such item.");
    // The same element changes its text, which is what a live region reads out.
    await waitFor(() =>
      expect(state).toHaveTextContent(/^Not sent\. The server/),
    );
  });

  it("stops saying that photos are kept for sending once they are sent or refused", async () => {
    server([], () => {
      throw new TypeError("Failed to fetch");
    });
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose(
      [1, 2].map((n) => new File(["raw"], `${n}.jpg`, { type: "image/jpeg" })),
    );
    const notice = await screen.findByText(/2 photos are kept on this device/);
    const [one, two] = await listFiles("library");

    await removeFile(one.id); // sent by the shell
    await waitFor(() =>
      expect(screen.getByText(/1 photo is kept on this device/)).toBeVisible(),
    );
    await refuseFile(two.id, "The server has no such item.");
    await waitFor(() => expect(notice).not.toBeInTheDocument());
    expect(
      screen.queryByText(/kept on this device and will be sent/),
    ).toBeNull();
  });

  it("counts the waiting photos toward the 20 an item holds", async () => {
    const held = Array.from({ length: 15 }, (_, i) => photo(i + 1));
    server(held);
    for (let n = 0; n < 5; n++)
      await queuePhoto(
        ITEM.id,
        "Frieren",
        new Blob(["a"], { type: "image/jpeg" }),
        `w${n}`,
      );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    await screen.findAllByText("Waiting to send");
    expect(screen.getByRole("button", { name: "Add photo" })).toBeDisabled();
    expect(screen.getByText(/at most 20 photos/)).toBeVisible();
  });

  it("says so when the device already holds as many waiting photos as it may", async () => {
    server([], () => {
      throw new TypeError("Failed to fetch");
    });
    for (let n = 0; n < MAX_QUEUED; n++)
      await queuePhoto(
        `item-${n}`,
        "t",
        new Blob(["a"], { type: "image/jpeg" }),
        `w${n}`,
      );
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "20 photos are already waiting on this device",
    );
    expect(await listFiles("library")).toHaveLength(MAX_QUEUED);
  });

  it("opens a photo large, and deletes it after a confirmation", async () => {
    const held = [photo(1), photo(2)];
    const seen = server(held);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "View photo 2 of 2" }),
    );
    const viewer = screen.getByRole("dialog", { name: "Photo" });
    expect(viewer).toHaveTextContent("photo 2 of 2");

    vi.mocked(window.confirm).mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("button", { name: "Delete photo" }));
    expect(seen.some((s) => s.method === "DELETE")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Delete photo" }));
    await waitFor(() =>
      expect(seen.find((s) => s.method === "DELETE")?.path).toBe(
        "/api/library/photos/p2",
      ),
    );
    // The viewer moves to the photo that is left.
    await waitFor(() => expect(viewer).toHaveTextContent("photo 1 of 1"));
  });

  it("closes the viewer on Escape", async () => {
    server([photo(1)]);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    fireEvent.click(
      await screen.findByRole("button", { name: /View photo 1/ }),
    );
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("moves focus into the viewer, keeps Tab inside it, and gives focus back on close", async () => {
    server([photo(1), photo(2)]);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    const thumb = await screen.findByRole("button", {
      name: "View photo 2 of 2",
    });
    thumb.focus();
    fireEvent.click(thumb);
    const dialog = screen.getByRole("dialog", { name: "Photo" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    const close = screen.getByRole("button", { name: "Close" });
    close.focus();
    fireEvent.keyDown(close, { key: "Tab" }); // Close is the last enabled control
    expect(screen.getByRole("button", { name: "Previous" })).toHaveFocus();
    fireEvent.keyDown(document.activeElement as HTMLElement, {
      key: "Tab",
      shiftKey: true,
    });
    expect(close).toHaveFocus();

    fireEvent.click(close);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(thumb).toHaveFocus();
  });

  it("gives focus back to the thumbnail after Escape", async () => {
    server([photo(1)]);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    const thumb = await screen.findByRole("button", { name: /View photo 1/ });
    thumb.focus();
    fireEvent.click(thumb);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(thumb).toHaveFocus();
  });

  it("covers the page with a solid background", async () => {
    server([photo(1)]);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    fireEvent.click(
      await screen.findByRole("button", { name: /View photo 1/ }),
    );
    expect(screen.getByRole("dialog").className).toMatch(/\bbg-black(?!\/)/);
  });

  it("says how many photos were not added when more are chosen than fit", async () => {
    const held = Array.from({ length: 18 }, (_, i) => photo(i + 1));
    server(held);
    renderWithQuery(<PhotoStrip item={ITEM} />);
    await screen.findByAltText("Frieren (18 of 18)");
    choose(
      [1, 2, 3, 4, 5].map(
        (n) => new File(["raw"], `${n}.jpg`, { type: "image/jpeg" }),
      ),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Only 2 more photos fit; 3 were not added.",
    );
    await waitFor(() => expect(held).toHaveLength(20));
  });

  it("says how many were added before a multi-upload failed", async () => {
    let calls = 0;
    const held: PhotoOut[] = [];
    server(held, () => {
      calls += 1;
      if (calls === 1) {
        const added = photo(1);
        held.push(added);
        return Response.json(added, { status: 201 });
      }
      return Response.json({ detail: "too big" }, { status: 422 });
    });
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose(
      [1, 2, 3].map(
        (n) => new File(["raw"], `${n}.jpg`, { type: "image/jpeg" }),
      ),
    );
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("too big");
    expect(alert).toHaveTextContent("1 photo was added before it failed");
  });
});
