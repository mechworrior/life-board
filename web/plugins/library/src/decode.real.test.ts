// Real decode, no mocks: the ponyfill reads the wasm from the zxing-wasm
// package the app bundles (same specifier as decoder.ts).
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import {
  BarcodeDetector,
  prepareZXingModule,
  ZXING_WASM_VERSION,
} from "barcode-detector/ponyfill";
import { beforeAll, expect, it } from "vitest";
import { renderEan13, withCheck } from "./ean13";
import { pickIsbn } from "./lib";

const require = createRequire(import.meta.url);
const ISBN = "9784065411100";
const PRICE = withCheck("192012345678");

let detector: BarcodeDetector;

beforeAll(async () => {
  const wasm = require.resolve("zxing-wasm/reader/zxing_reader.wasm");
  await prepareZXingModule({
    overrides: { wasmBinary: readFileSync(wasm).buffer as ArrayBuffer },
    fireImmediately: true,
  });
  detector = new BarcodeDetector({ formats: ["ean_13"] });
});

// jsdom has no ImageData; the detector accepts any object tagged as one.
class FakeImageData {
  readonly [Symbol.toStringTag] = "ImageData";
  constructor(
    readonly data: Uint8ClampedArray,
    readonly width: number,
    readonly height: number,
  ) {}
}
globalThis.ImageData ??= FakeImageData as unknown as typeof ImageData;

const scan = async (codes: string[]) => {
  const { data, width, height } = renderEan13(codes);
  const image = new FakeImageData(data, width, height) as unknown as ImageData;
  return (await detector.detect(image)).map((b) => b.rawValue);
};

it("the bundled glue and the zxing-wasm package are the same version", () => {
  // package.json is not exported; it sits two levels above the wasm
  const wasm = require.resolve("zxing-wasm/reader/zxing_reader.wasm");
  const pkg = JSON.parse(
    readFileSync(join(dirname(wasm), "..", "..", "package.json"), "utf8"),
  ) as { name: string; version: string };
  expect(pkg.name).toBe("zxing-wasm");
  expect(pkg.version).toBe(ZXING_WASM_VERSION);
});

it("decodes an ISBN barcode", async () => {
  const values = await scan([ISBN]);
  expect(values).toEqual([ISBN]);
  expect(pickIsbn(values)).toBe(ISBN);
});

it("picks the ISBN from a 978 + 192 pair", async () => {
  const values = await scan([PRICE, ISBN]);
  expect(values.sort()).toEqual([ISBN, PRICE].sort());
  expect(pickIsbn(values)).toBe(ISBN);
});

it("finds no ISBN in a 192 code alone", async () => {
  const values = await scan([PRICE]);
  expect(values).toEqual([PRICE]);
  expect(pickIsbn(values)).toBeNull();
});
