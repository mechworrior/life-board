import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import AddItemSheet from "./AddItemSheet";
import BarcodeScanner from "./BarcodeScanner";
import CheckOwnedSheet from "./CheckOwnedSheet";
import { loadDecoder } from "./decoder";
import { type Call, makeItem, mockApi, renderWithQuery } from "./test-utils";

vi.mock("./decoder", () => ({ loadDecoder: vi.fn() }));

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
});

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
  Object.defineProperty(HTMLMediaElement.prototype, "readyState", {
    configurable: true,
    get: () => 4,
  });
  const onDetected = vi.fn();
  renderWithQuery(<BarcodeScanner onDetected={onDetected} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Live camera" }));
  await waitFor(() => expect(onDetected).toHaveBeenCalledWith(ISBN));
  expect(stop).toHaveBeenCalledTimes(2);
  Reflect.deleteProperty(HTMLMediaElement.prototype, "readyState");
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
