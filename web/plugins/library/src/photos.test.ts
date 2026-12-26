import { describe, expect, it, vi } from "vitest";
import {
  type Env,
  fitWithin,
  MAX_SIDE,
  PhotoError,
  QUALITY,
  resizePhoto,
} from "./photos";

// A canvas and a decoder that only record what they are asked.
function fakeEnv(size = { width: 4000, height: 3000 }) {
  const drawn: number[][] = [];
  const context = {
    fillStyle: "",
    imageSmoothingQuality: "",
    fillRect: vi.fn(),
    drawImage: vi.fn((_img: unknown, ...rest: number[]) => drawn.push(rest)),
  };
  const canvas = {
    width: 0,
    height: 0,
    getContext: vi.fn(() => context),
    toBlob: vi.fn((done: (b: Blob | null) => void) =>
      done(new Blob(["jpeg"], { type: "image/jpeg" })),
    ),
  };
  const bitmap = { ...size, close: vi.fn() };
  const env = {
    createBitmap: vi.fn(async (_f: Blob, _orientation: boolean) => bitmap),
    createCanvas: vi.fn((width: number, height: number) => {
      canvas.width = width;
      canvas.height = height;
      return canvas;
    }),
  };
  return {
    env: env as unknown as Env & typeof env,
    canvas,
    context,
    bitmap,
    drawn,
  };
}

describe("fitWithin", () => {
  it.each([
    [
      { width: 4000, height: 3000 },
      { width: 1600, height: 1200 },
    ],
    [
      { width: 3000, height: 4000 },
      { width: 1200, height: 1600 },
    ],
    [
      { width: 1600, height: 1600 },
      { width: 1600, height: 1600 },
    ],
    [
      { width: 800, height: 600 },
      { width: 800, height: 600 },
    ], // never enlarged
    [
      { width: 10000, height: 3 },
      { width: 1600, height: 1 },
    ], // never zero
    [
      { width: 1, height: 1 },
      { width: 1, height: 1 },
    ],
  ])("%j fits as %j", (from, to) => {
    expect(fitWithin(from)).toEqual(to);
  });

  it("takes another limit", () => {
    expect(fitWithin({ width: 400, height: 200 }, 100)).toEqual({
      width: 100,
      height: 50,
    });
  });
});

describe("resizePhoto", () => {
  it("draws the photo smaller onto a canvas and writes a JPEG at 0.85", async () => {
    const { env, canvas, context, drawn, bitmap } = fakeEnv();
    const blob = await resizePhoto(new Blob(["raw"]), env);
    expect(blob.type).toBe("image/jpeg");
    expect([canvas.width, canvas.height]).toEqual([1600, 1200]);
    expect(drawn).toEqual([[0, 0, 1600, 1200]]);
    expect(canvas.toBlob).toHaveBeenCalledWith(
      expect.any(Function),
      "image/jpeg",
      QUALITY,
    );
    expect(QUALITY).toBe(0.85);
    expect(MAX_SIDE).toBe(1600);
    expect(context.fillStyle).toBe("#fff");
    expect(context.fillRect).toHaveBeenCalledWith(0, 0, 1600, 1200);
    expect(bitmap.close).toHaveBeenCalledOnce();
  });

  it("asks the decoder to turn the photo upright first", async () => {
    // The decoder returns the rotated size: a portrait photo is taller than wide.
    const { env, canvas } = fakeEnv({ width: 3000, height: 4000 });
    await resizePhoto(new Blob(["raw"]), env);
    expect(env.createBitmap).toHaveBeenCalledTimes(1);
    expect(env.createBitmap.mock.calls[0][1]).toBe(true);
    expect([canvas.width, canvas.height]).toEqual([1200, 1600]);
  });

  it("decodes without the option in a browser that does not know it", async () => {
    const { env } = fakeEnv();
    env.createBitmap.mockRejectedValueOnce(new TypeError("unknown option"));
    await resizePhoto(new Blob(["raw"]), env);
    expect(env.createBitmap.mock.calls.map((c) => c[1])).toEqual([true, false]);
  });

  it("keeps a small photo's size", async () => {
    const { env, canvas } = fakeEnv({ width: 640, height: 480 });
    await resizePhoto(new Blob(["raw"]), env);
    expect([canvas.width, canvas.height]).toEqual([640, 480]);
  });

  it("says so when the file is not an image the browser can decode", async () => {
    const { env } = fakeEnv();
    env.createBitmap.mockRejectedValue(
      new DOMException("bad", "InvalidStateError"),
    );
    await expect(resizePhoto(new Blob(["x"]), env)).rejects.toThrow(PhotoError);
  });

  it("says so when the canvas gives nothing, and still frees the bitmap", async () => {
    const { env, canvas, bitmap } = fakeEnv();
    canvas.toBlob.mockImplementation((done) => done(null));
    await expect(resizePhoto(new Blob(["x"]), env)).rejects.toThrow(PhotoError);
    expect(bitmap.close).toHaveBeenCalledOnce();
  });
});
