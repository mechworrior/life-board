import { afterEach, expect, it, vi } from "vitest";
import { loadDecoder } from "./decoder";

const prepare = vi.fn();
const ponyDetect = vi.fn(async () => [{ rawValue: "from-wasm" }]);

vi.mock("barcode-detector/ponyfill", () => ({
  prepareZXingModule: (o: unknown) => prepare(o),
  BarcodeDetector: class {
    detect = ponyDetect;
  },
}));

const image = {} as ImageBitmap;

function stubNative(formats: string[]) {
  const detect = vi.fn(async () => [{ rawValue: "from-native" }]);
  vi.stubGlobal(
    "BarcodeDetector",
    class {
      static getSupportedFormats = async () => formats;
      detect = detect;
    },
  );
  return detect;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("uses the native detector when it supports ean_13", async () => {
  const native = stubNative(["qr_code", "ean_13"]);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-native"]);
  expect(native).toHaveBeenCalledWith(image);
  expect(prepare).not.toHaveBeenCalled();
});

it("uses the wasm ponyfill when there is no native detector", async () => {
  vi.stubGlobal("BarcodeDetector", undefined);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(prepare).toHaveBeenCalledTimes(1);
});

it("uses the wasm ponyfill when native lacks ean_13", async () => {
  const native = stubNative(["qr_code"]);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(native).not.toHaveBeenCalled();
});

it("serves the wasm from our own build, not the CDN", async () => {
  vi.stubGlobal("BarcodeDetector", undefined);
  await loadDecoder();
  const arg = prepare.mock.calls.at(0)?.at(0) as {
    overrides: { locateFile: (p: string, prefix: string) => string };
  };
  const { overrides } = arg;
  const url = overrides.locateFile("zxing_reader.wasm", "https://cdn/");
  expect(url).toMatch(/zxing_reader.*\.wasm/);
  expect(url).not.toContain("cdn");
  expect(overrides.locateFile("other.js", "https://cdn/")).toBe(
    "https://cdn/other.js",
  );
});
