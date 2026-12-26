import type { PhotoOut } from "@lifeboard/api-client";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PhotoStrip } from "./PhotoStrip";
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

const choose = (files: File[]) =>
  fireEvent.change(screen.getByTestId("photo-input"), {
    target: { files },
  });

beforeEach(() => {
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
    expect(appended).toHaveLength(1);
    const [field, sent, filename] = appended[0] as Appended;
    expect(field).toBe("file");
    expect(filename).toBe("photo.jpg");
    expect(sent.type).toBe("image/jpeg"); // the resized one, not the original
    expect(sent.size).toBe(5);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says that photos need a connection when the server cannot be reached", async () => {
    server([], () => {
      throw new TypeError("Failed to fetch");
    });
    renderWithQuery(<PhotoStrip item={ITEM} />);
    choose([new File(["raw"], "a.jpg", { type: "image/jpeg" })]);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Photos need a connection",
    );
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

  it("does not offer to add a photo to an item the server does not have yet", async () => {
    server([]);
    renderWithQuery(<PhotoStrip item={ITEM} unsent />);
    expect(screen.getByRole("button", { name: "Add photo" })).toBeDisabled();
    expect(
      screen.getByText(/once this item has reached the server/),
    ).toBeVisible();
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
