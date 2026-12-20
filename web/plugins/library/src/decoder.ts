import wasmUrl from "zxing-wasm/reader/zxing_reader.wasm?url";

// Raw EAN-13 values found in an image, a video frame or a canvas. Rejects with
// DecoderLoadError when the fallback decoder could not be loaded.
export type Detect = (image: ImageBitmapSource) => Promise<string[]>;

interface Detector {
  detect(image: ImageBitmapSource): Promise<{ rawValue: string }[]>;
}

interface DetectorClass {
  new (options: { formats: string[] }): Detector;
  getSupportedFormats(): Promise<readonly string[]>;
}

// The decoder itself could not be loaded (say, a dropped connection), as
// opposed to an image it could not read. Loading again may work.
export class DecoderLoadError extends Error {}

const wrap =
  (d: Detector): Detect =>
  async (image) =>
    (await d.detect(image)).map((b) => b.rawValue);

// One object for every load, so a second scan reuses the instantiated wasm.
const overrides = {
  locateFile: (path: string, prefix: string) =>
    path.endsWith(".wasm") ? wasmUrl : prefix + path,
};

// zxing-wasm, served from our own build (never the library's default CDN).
async function loadWasm(): Promise<Detect> {
  try {
    const { BarcodeDetector, prepareZXingModule, purgeZXingModule } =
      await import("barcode-detector/ponyfill");
    try {
      // awaited here, or a failed download would look like a bad image
      await prepareZXingModule({ overrides, fireImmediately: true });
    } catch (e) {
      // the library keeps the failed promise; forget it so a retry downloads
      purgeZXingModule();
      throw e;
    }
    return wrap(new BarcodeDetector({ formats: ["ean_13"] }));
  } catch (cause) {
    throw new DecoderLoadError("Barcode decoder failed to load", { cause });
  }
}

// Some devices claim ean_13 but have no working service, which shows only as a
// rejected detect(). From the first rejection on, the wasm decoder takes over.
function withFallback(native: Detect): Detect {
  let fallback: Promise<Detect> | undefined;
  return async (image) => {
    if (!fallback) {
      try {
        return await native(image);
      } catch {
        fallback ??= loadWasm();
      }
    }
    return (await fallback)(image);
  };
}

// The browser's own detector when it reads EAN-13, else the wasm one.
export async function loadDecoder(): Promise<Detect> {
  const Native = (globalThis as { BarcodeDetector?: DetectorClass })
    .BarcodeDetector;
  if (Native) {
    try {
      if ((await Native.getSupportedFormats()).includes("ean_13"))
        return withFallback(wrap(new Native({ formats: ["ean_13"] })));
    } catch {
      // fall through to the wasm decoder
    }
  }
  return loadWasm();
}
