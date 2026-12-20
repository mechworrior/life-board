// The real ponyfill and wasm behind a failing, then working, network.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { expect, it, vi } from "vitest";
import { DecoderLoadError, loadDecoder } from "./decoder";
import { renderEan13 } from "./ean13";

const ISBN = "9784065411100";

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

it("reports a wasm that cannot be fetched, fetches it again, then keeps it", async () => {
  const wasm = readFileSync(
    createRequire(import.meta.url).resolve(
      "zxing-wasm/reader/zxing_reader.wasm",
    ),
  );
  vi.spyOn(console, "error").mockImplementation(() => {});
  let online = false;
  const fetched = vi.fn(async (_url: unknown) => {
    if (!online) throw new TypeError("Failed to fetch");
    return new Response(wasm, {
      headers: { "Content-Type": "application/wasm" },
    });
  });
  vi.stubGlobal("fetch", fetched);

  await expect(loadDecoder()).rejects.toBeInstanceOf(DecoderLoadError);
  online = true;
  const before = fetched.mock.calls.length;
  const detect = await loadDecoder();
  expect(fetched).toHaveBeenCalledTimes(before + 1);
  const { data, width, height } = renderEan13([ISBN]);
  const image = new FakeImageData(data, width, height) as unknown as ImageData;
  expect(await detect(image)).toEqual([ISBN]);

  await loadDecoder(); // the next scan
  expect(fetched).toHaveBeenCalledTimes(before + 1);
  for (const [url] of fetched.mock.calls) {
    expect(String(url)).toContain("zxing_reader");
    expect(String(url)).not.toContain("jsdelivr");
  }
});
