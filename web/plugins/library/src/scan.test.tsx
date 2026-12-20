import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { StrictMode, useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import BarcodeScanner from "./BarcodeScanner";
import CheckOwnedSheet from "./CheckOwnedSheet";
import { DecoderLoadError, type Detect, loadDecoder } from "./decoder";
import {
  type Call,
  deferred,
  makeItem,
  mockApi,
  renderWithQuery,
} from "./test-utils";

vi.mock("./decoder", async (original) => ({
  ...(await original<typeof import("./decoder")>()),
  loadDecoder: vi.fn(),
}));

const ISBN = "9784088820002";
const PRICE = "1920123456784";

const decodes = (...values: string[]) =>
  vi.mocked(loadDecoder).mockResolvedValue(async () => values);

function setCamera(secure: boolean, getUserMedia?: () => Promise<unknown>) {
  Object.defineProperty(window, "isSecureContext", {
    configurable: true,
    value: secure,
  });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: getUserMedia ? { getUserMedia } : undefined,
  });
}

function fakeStream() {
  const stop = vi.fn();
  return { stop, stream: { getTracks: () => [{ stop }, { stop }] } };
}

beforeEach(() => {
  setCamera(false);
  globalThis.createImageBitmap = vi.fn(async () => ({
    close() {},
  })) as unknown as typeof createImageBitmap;
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  Reflect.deleteProperty(HTMLMediaElement.prototype, "readyState");
  Reflect.deleteProperty(document, "hidden");
});

const videoHasFrames = () =>
  Object.defineProperty(HTMLMediaElement.prototype, "readyState", {
    configurable: true,
    get: () => 4,
  });

const liveButton = () => screen.getByRole("button", { name: "Live camera" });
const cancel = () =>
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
// Long enough for a pending promise to land, or a wrongly kept loop to tick.
const settle = (ms = 50) => act(() => new Promise((r) => setTimeout(r, ms)));

// Closes like the real sheets do: the scanner unmounts.
function Closable({ onDetected }: { onDetected: (isbn: string) => void }) {
  const [open, setOpen] = useState(true);
  return open ? (
    <BarcodeScanner onDetected={onDetected} onClose={() => setOpen(false)} />
  ) : (
    <p>closed</p>
  );
}

const photo = (label: "Take photo" | "From library") =>
  fireEvent.change(screen.getByLabelText(label), {
    target: { files: [new File(["x"], "b.jpg", { type: "image/jpeg" })] },
  });

const addHandler = (c: Call) =>
  c.path === "/api/library/lookup"
    ? { status: "not_found", isbn13: ISBN, source: "ndl", fields: null }
    : c.path === "/api/library/check-owned"
      ? { verdict: "owned", items: [makeItem({ title: "Berserk" })] }
      : makeItem();

it("scanning in AddItemSheet fills the ISBN and runs the lookup", async () => {
  decodes(ISBN);
  const calls = mockApi(addHandler);
  renderWithQuery(<AddItemSheet />);
  fireEvent.click(screen.getByRole("button", { name: "Scan" }));
  await screen.findByText("Take photo");
  photo("From library");
  await screen.findByText(`ISBN ${ISBN}`);
  await waitFor(() =>
    expect(calls.some((c) => c.path === "/api/library/lookup")).toBe(true),
  );
});

it("scanning in CheckOwnedSheet fills the input and runs the check", async () => {
  decodes(ISBN);
  const calls = mockApi(addHandler);
  renderWithQuery(<CheckOwnedSheet />);
  fireEvent.click(screen.getByRole("button", { name: "Scan" }));
  await screen.findByText("Take photo");
  photo("Take photo");
  await screen.findByText("Already owned");
  expect(screen.getByLabelText("ISBN or title")).toHaveValue(ISBN);
  expect(calls[0]?.query.get("isbn")).toBe(ISBN);
});

it("a 192 code alone gives No ISBN barcode found", async () => {
  decodes(PRICE);
  const onDetected = vi.fn();
  renderWithQuery(<BarcodeScanner onDetected={onDetected} onClose={vi.fn()} />);
  photo("From library");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /No ISBN barcode found.*978/,
  );
  expect(onDetected).not.toHaveBeenCalled();
});

it("with both 192 and 978 codes the ISBN wins", async () => {
  decodes(PRICE, ISBN);
  const onDetected = vi.fn();
  const onClose = vi.fn();
  renderWithQuery(<BarcodeScanner onDetected={onDetected} onClose={onClose} />);
  photo("Take photo");
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
  expect(onClose).toHaveBeenCalled();
});

it("a non-secure context hides the live camera but keeps both photo inputs", () => {
  setCamera(false, async () => fakeStream().stream);
  renderWithQuery(<BarcodeScanner onDetected={vi.fn()} onClose={vi.fn()} />);
  expect(screen.queryByText("Live camera")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Take photo")).toHaveAttribute(
    "capture",
    "environment",
  );
  expect(screen.getByLabelText("From library")).not.toHaveAttribute("capture");
});

it("a secure context offers the live camera, and Cancel stops the tracks", async () => {
  const { stop, stream } = fakeStream();
  const getUserMedia = vi.fn(async () => stream);
  setCamera(true, getUserMedia);
  decodes();
  const onClose = vi.fn();
  renderWithQuery(<BarcodeScanner onDetected={vi.fn()} onClose={onClose} />);
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  await screen.findByLabelText("Camera preview");
  expect(getUserMedia).toHaveBeenCalledWith({
    video: { facingMode: "environment" },
    audio: false,
  });
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(stop).toHaveBeenCalledTimes(2);
  expect(onClose).toHaveBeenCalled();
});

it("unmounting stops the tracks", async () => {
  const { stop, stream } = fakeStream();
  setCamera(true, async () => stream);
  decodes();
  const { unmount } = renderWithQuery(
    <BarcodeScanner onDetected={vi.fn()} onClose={vi.fn()} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  await screen.findByLabelText("Camera preview");
  unmount();
  expect(stop).toHaveBeenCalledTimes(2);
});

it("a live frame with an ISBN is reported and stops the tracks", async () => {
  const { stop, stream } = fakeStream();
  setCamera(true, async () => stream);
  decodes(PRICE, ISBN);
  videoHasFrames();
  const onDetected = vi.fn();
  renderWithQuery(<BarcodeScanner onDetected={onDetected} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
  expect(stop).toHaveBeenCalledTimes(2);
});

it("explains a denied camera permission", async () => {
  setCamera(true, async () => {
    throw Object.assign(new Error("no"), { name: "NotAllowedError" });
  });
  renderWithQuery(<BarcodeScanner onDetected={vi.fn()} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/permission/i);
});

it("explains a missing camera", async () => {
  setCamera(true, async () => {
    throw Object.assign(new Error("none"), { name: "NotFoundError" });
  });
  renderWithQuery(<BarcodeScanner onDetected={vi.fn()} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/No camera/);
});

it("a double tap asks for one camera", async () => {
  const { stop, stream } = fakeStream();
  const grant = deferred<unknown>();
  const getUserMedia = vi.fn(() => grant.promise);
  setCamera(true, getUserMedia);
  decodes();
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  fireEvent.click(liveButton());
  grant.resolve(stream);
  await screen.findByLabelText("Camera preview");
  expect(getUserMedia).toHaveBeenCalledTimes(1);
  cancel();
  expect(stop).toHaveBeenCalledTimes(2);
});

it("the camera can be started again after a refusal", async () => {
  const getUserMedia = vi.fn(async () => fakeStream().stream);
  getUserMedia.mockRejectedValueOnce(
    Object.assign(new Error("no"), { name: "NotAllowedError" }),
  );
  setCamera(true, getUserMedia);
  decodes();
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  await screen.findByRole("alert");
  fireEvent.click(liveButton());
  await screen.findByLabelText("Camera preview");
});

it("a camera granted after Cancel is stopped", async () => {
  const { stop, stream } = fakeStream();
  const grant = deferred<unknown>();
  setCamera(true, () => grant.promise);
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  cancel();
  grant.resolve(stream);
  await waitFor(() => expect(stop).toHaveBeenCalledTimes(2));
});

it("the preview shows the camera", async () => {
  const { stream } = fakeStream();
  setCamera(true, async () => stream);
  decodes();
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  const video = await screen.findByLabelText("Camera preview");
  expect((video as HTMLVideoElement).srcObject).toBe(stream);
});

it("keeps reading frames past an empty one and a bad one", async () => {
  setCamera(true, async () => fakeStream().stream);
  videoHasFrames();
  const detect = vi
    .fn<Detect>()
    .mockResolvedValueOnce([])
    .mockRejectedValueOnce(new Error("bad frame"))
    .mockResolvedValue([ISBN]);
  vi.mocked(loadDecoder).mockResolvedValue(detect);
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  fireEvent.click(liveButton());
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN), {
    timeout: 3000,
  });
  expect(detect).toHaveBeenCalledTimes(3);
});

it("a live result arriving after Cancel is dropped", async () => {
  setCamera(true, async () => fakeStream().stream);
  videoHasFrames();
  const result = deferred<string[]>();
  const detect = vi.fn<Detect>(() => result.promise);
  vi.mocked(loadDecoder).mockResolvedValue(detect);
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  fireEvent.click(liveButton());
  await waitFor(() => expect(detect).toHaveBeenCalled());
  cancel();
  result.resolve([ISBN]);
  await settle();
  expect(onDetected).not.toHaveBeenCalled();
});

it("a photo result arriving after Cancel is dropped", async () => {
  const result = deferred<string[]>();
  const detect = vi.fn<Detect>(() => result.promise);
  vi.mocked(loadDecoder).mockResolvedValue(detect);
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  photo("From library");
  await waitFor(() => expect(detect).toHaveBeenCalled());
  cancel();
  result.resolve([ISBN]);
  await settle();
  expect(onDetected).not.toHaveBeenCalled();
});

it("stops the camera when the page is hidden, and can start it again", async () => {
  const { stop, stream } = fakeStream();
  setCamera(true, async () => stream);
  decodes();
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  await screen.findByLabelText("Camera preview");
  fireEvent(document, new Event("visibilitychange")); // still visible
  expect(stop).not.toHaveBeenCalled();
  const hidden = vi.fn(() => true);
  Object.defineProperty(document, "hidden", {
    configurable: true,
    get: hidden,
  });
  fireEvent(document, new Event("visibilitychange"));
  expect(stop).toHaveBeenCalledTimes(2);
  expect(screen.queryByLabelText("Camera preview")).not.toBeInTheDocument();
  hidden.mockReturnValue(false);
  fireEvent.click(liveButton());
  await screen.findByLabelText("Camera preview");
});

it("a camera granted while the page is hidden is stopped", async () => {
  const { stop, stream } = fakeStream();
  setCamera(true, async () => stream);
  Object.defineProperty(document, "hidden", {
    configurable: true,
    value: true,
  });
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  fireEvent.click(liveButton());
  await waitFor(() => expect(stop).toHaveBeenCalledTimes(2));
  expect(liveButton()).toBeInTheDocument();
});

it("live: a scanner that fails to load says so, stops, and loads again", async () => {
  const { stop, stream } = fakeStream();
  setCamera(true, async () => stream);
  videoHasFrames();
  decodes(ISBN);
  vi.mocked(loadDecoder).mockRejectedValueOnce(new DecoderLoadError());
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  fireEvent.click(liveButton());
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /scanner failed to load/i,
  );
  expect(stop).toHaveBeenCalledTimes(2);
  await settle(300);
  expect(loadDecoder).toHaveBeenCalledTimes(1);
  fireEvent.click(liveButton());
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it("live: a fallback decoder that fails to load is dropped too", async () => {
  setCamera(true, async () => fakeStream().stream);
  videoHasFrames();
  decodes(ISBN);
  vi.mocked(loadDecoder).mockResolvedValueOnce(async () => {
    throw new DecoderLoadError();
  });
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  fireEvent.click(liveButton());
  await screen.findByText(/scanner failed to load/i);
  fireEvent.click(liveButton());
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it("a load that fails after the page was hidden is not kept", async () => {
  setCamera(true, async () => fakeStream().stream);
  videoHasFrames();
  decodes(ISBN);
  const gate = deferred();
  vi.mocked(loadDecoder).mockImplementationOnce(async () => {
    await gate.promise;
    throw new DecoderLoadError();
  });
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  fireEvent.click(liveButton());
  await screen.findByLabelText("Camera preview");
  const hidden = vi.fn(() => true);
  Object.defineProperty(document, "hidden", {
    configurable: true,
    get: hidden,
  });
  fireEvent(document, new Event("visibilitychange"));
  hidden.mockReturnValue(false);
  gate.resolve();
  await settle();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.click(liveButton());
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it("photo: a scanner that fails to load says so and loads again", async () => {
  decodes(ISBN);
  vi.mocked(loadDecoder).mockRejectedValueOnce(new DecoderLoadError());
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  photo("From library");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    /scanner failed to load/i,
  );
  photo("From library");
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it("an unreadable photo says so, and another one can be chosen", async () => {
  decodes(ISBN);
  vi.mocked(createImageBitmap).mockRejectedValueOnce(new Error("not an image"));
  const onDetected = vi.fn();
  renderWithQuery(<Closable onDetected={onDetected} />);
  photo("From library");
  expect(screen.getByText("Reading...")).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not read that image.",
  );
  expect(screen.queryByText("Reading...")).not.toBeInTheDocument();
  expect(screen.getByLabelText("From library")).toBeEnabled();
  photo("From library");
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it("clears the photo input, so the same photo can be chosen again", () => {
  decodes();
  renderWithQuery(<Closable onDetected={vi.fn()} />);
  // jsdom can't fill a file input, so watch for the reset
  const set = vi.fn();
  Object.defineProperty(screen.getByLabelText("From library"), "value", {
    configurable: true,
    get: () => "C:\\fakepath\\b.jpg",
    set,
  });
  photo("From library");
  expect(set).toHaveBeenCalledWith("");
});

it("still reports under StrictMode, which mounts twice", async () => {
  decodes(ISBN);
  const onDetected = vi.fn();
  // outermost: React only mounts twice when the root's first child is strict
  render(
    <StrictMode>
      <Closable onDetected={onDetected} />
    </StrictMode>,
  );
  photo("From library");
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
});

it.each([
  ["AddItemSheet", AddItemSheet, "ISBN"],
  ["CheckOwnedSheet", CheckOwnedSheet, "ISBN or title"],
])("Cancel in %s goes back to the form", async (_name, Sheet, label) => {
  mockApi(addHandler);
  renderWithQuery(<Sheet />);
  fireEvent.click(screen.getByRole("button", { name: "Scan" }));
  await screen.findByText("Take photo");
  cancel();
  expect(screen.getByLabelText(label)).toBeInTheDocument();
  expect(screen.queryByText("Take photo")).not.toBeInTheDocument();
});
