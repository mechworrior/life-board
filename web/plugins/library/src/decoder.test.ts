import { afterEach, expect, it, vi } from "vitest";
import { DecoderLoadError, loadDecoder } from "./decoder";

const prepare = vi.fn();
const purge = vi.fn();
const ponyOptions = vi.fn();
const ponyDetect = vi.fn(async (_image: unknown) => [
  { rawValue: "from-wasm" },
]);

vi.mock("barcode-detector/ponyfill", () => ({
  prepareZXingModule: (o: unknown) => prepare(o),
  purgeZXingModule: () => purge(),
  BarcodeDetector: class {
    constructor(options: unknown) {
      ponyOptions(options);
    }
    detect = ponyDetect;
  },
}));

const image = {} as ImageBitmap;

function stubNative(formats: string[]) {
  const detect = vi.fn(async (_image: unknown) => [
    { rawValue: "from-native" },
  ]);
  const options = vi.fn();
  const getSupportedFormats = vi.fn(async () => formats);
  vi.stubGlobal(
    "BarcodeDetector",
    class {
      static getSupportedFormats = getSupportedFormats;
      constructor(o: unknown) {
        options(o);
      }
      detect = detect;
    },
  );
  return { detect, options, getSupportedFormats };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

it("uses the native detector when it supports ean_13", async () => {
  const native = stubNative(["qr_code", "ean_13"]);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-native"]);
  expect(native.detect).toHaveBeenCalledWith(image);
  expect(native.options).toHaveBeenCalledWith({ formats: ["ean_13"] });
  expect(prepare).not.toHaveBeenCalled();
});

it("uses the wasm ponyfill when there is no native detector", async () => {
  vi.stubGlobal("BarcodeDetector", undefined);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(prepare).toHaveBeenCalledTimes(1);
  expect(ponyOptions).toHaveBeenCalledWith({ formats: ["ean_13"] });
});

it("uses the wasm ponyfill when native lacks ean_13", async () => {
  const native = stubNative(["qr_code"]);
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(native.detect).not.toHaveBeenCalled();
});

it("uses the wasm ponyfill when native cannot list its formats", async () => {
  const native = stubNative(["ean_13"]);
  native.getSupportedFormats.mockRejectedValue(new Error("no service"));
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
});

it("reads the same image with the ponyfill once native rejects, and stays there", async () => {
  const native = stubNative(["ean_13"]);
  native.detect.mockRejectedValue(new DOMException("x", "NotSupportedError"));
  const detect = await loadDecoder();
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(ponyDetect).toHaveBeenCalledWith(image);
  expect(await detect(image)).toEqual(["from-wasm"]);
  expect(native.detect).toHaveBeenCalledTimes(1);
  expect(prepare).toHaveBeenCalledTimes(1);
});

it("says so when native rejects and the ponyfill cannot load", async () => {
  const native = stubNative(["ean_13"]);
  native.detect.mockRejectedValue(new DOMException("x", "NotSupportedError"));
  prepare.mockRejectedValueOnce(new Error("offline"));
  const detect = await loadDecoder();
  await expect(detect(image)).rejects.toBeInstanceOf(DecoderLoadError);
});

it("an image the ponyfill cannot read is not a load failure", async () => {
  vi.stubGlobal("BarcodeDetector", undefined);
  ponyDetect.mockRejectedValueOnce(new Error("bad frame"));
  const detect = await loadDecoder();
  const error = await detect(image).catch((e) => e);
  expect(error).not.toBeInstanceOf(DecoderLoadError);
  expect(await detect(image)).toEqual(["from-wasm"]);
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
