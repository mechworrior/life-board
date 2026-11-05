import wasmUrl from "zxing-wasm/reader/zxing_reader.wasm?url";

// Raw EAN-13 values found in an image, a video frame or a canvas.
export type Detect = (image: ImageBitmapSource) => Promise<string[]>;

interface Detector {
  detect(image: ImageBitmapSource): Promise<{ rawValue: string }[]>;
}

interface DetectorClass {
  new (options: { formats: string[] }): Detector;
  getSupportedFormats(): Promise<readonly string[]>;
}

const wrap =
  (d: Detector): Detect =>
  async (image) =>
    (await d.detect(image)).map((b) => b.rawValue);

// The browser's own detector when it reads EAN-13, else zxing-wasm served
// from our own build (never the library's default CDN).
export async function loadDecoder(): Promise<Detect> {
  const Native = (globalThis as { BarcodeDetector?: DetectorClass })
    .BarcodeDetector;
  if (Native) {
    try {
      if ((await Native.getSupportedFormats()).includes("ean_13")) {
        return wrap(new Native({ formats: ["ean_13"] }));
      }
    } catch {
      // fall through to the wasm decoder
    }
  }
  const { BarcodeDetector, prepareZXingModule } = await import(
    "barcode-detector/ponyfill"
  );
  prepareZXingModule({
    overrides: {
      locateFile: (path: string, prefix: string) =>
        path.endsWith(".wasm") ? wasmUrl : prefix + path,
    },
  });
  return wrap(new BarcodeDetector({ formats: ["ean_13"] }));
}
